"""Cola de trabajos persistente sobre la base de datos.

Autocuración:
- Cada trabajo en curso tiene un "lease". Si el motor se cae (apagón, actualización
  de Windows), al volver los trabajos con el lease vencido regresan a la cola.
- Los fallos se reintentan con espera exponencial (30 s, 1 min, 2 min... máx. 1 h).
- Tras max_attempts el trabajo queda "dead" y se avisa.
- Los trabajos de GPU van de uno en uno: Whisper, el LLM, Qwen3-VL y Demucs no
  caben juntos en 8 GB de VRAM.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..storage.models import Job, utcnow

RESOURCES = {"cpu", "gpu", "net"}
CONCURRENCY = {"cpu": 2, "gpu": 1, "net": 3}
# Corto y renovado por un latido (Worker): si el motor se cae, el trabajo vuelve a la cola en minutos.
LEASE = timedelta(minutes=5)
# De cada grupo solo corre un trabajo a la vez: los de campañas tocan las mismas filas, y una sola
# descarga grande a la vez deja siempre sitio en "net" para publicar y entregar.
EXCLUSIVE = (
    frozenset({"campaigns_sync", "cr_briefs", "cr_autojoin", "sources_scan"}),
    frozenset({"source_import"}),
)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(30 * 2 ** max(attempts - 1, 0), 3600))


class JobQueue:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def enqueue(self, kind: str, payload: dict[str, Any] | None = None, *, resource: str = "cpu",
                priority: int = 100, max_attempts: int = 5, delay: timedelta | None = None) -> int:
        if resource not in RESOURCES:
            raise ValueError(f"Recurso desconocido: {resource}")
        with self._sessions.begin() as db:
            job = Job(kind=kind, payload=payload or {}, resource=resource, priority=priority,
                      max_attempts=max_attempts, run_after=utcnow() + (delay or timedelta()))
            db.add(job)
            db.flush()
            return job.id

    def renew(self, job_id: int) -> None:
        """Latido: el trabajo sigue vivo, se alarga su lease."""
        with self._sessions.begin() as db:
            db.execute(update(Job).where(Job.id == job_id, Job.status == "running")
                       .values(lease_until=utcnow() + LEASE))

    def recover_stale(self, alive: frozenset[int] | set[int] = frozenset()) -> int:
        """Devuelve a la cola los trabajos que quedaron a medias. `alive` = los que este mismo motor
        sigue ejecutando (tras suspender el PC su lease puede haber vencido sin que se cayera nada)."""
        now = utcnow()
        with self._sessions.begin() as db:
            rows = db.scalars(select(Job).where(Job.status == "running")).all()
            n = 0
            for job in rows:
                if job.id in alive:
                    continue
                if _aware(job.lease_until) is None or _aware(job.lease_until) < now:
                    job.status, job.lease_until = "queued", None
                    job.last_error = "Recuperado tras un cierre inesperado"
                    n += 1
            return n

    def claim(self, resource: str) -> Job | None:
        now = utcnow()
        with self._sessions.begin() as db:
            running = db.execute(select(Job.kind, Job.resource).where(Job.status == "running")).all()
            if sum(r == resource for _, r in running) >= CONCURRENCY[resource]:
                return None
            kinds = {k for k, _ in running}
            blocked = set().union(*(group for group in EXCLUSIVE if group & kinds))
            # La fecha se filtra en SQL: si no, los trabajos programados para más tarde (métricas a 7 días,
            # subidas de mañana) llenan la lista de candidatos y tapan a los que ya tocan.
            query = select(Job).where(Job.status == "queued", Job.resource == resource, Job.run_after <= now)
            if blocked:
                query = query.where(Job.kind.not_in(blocked))
            for job in db.scalars(query.order_by(Job.priority, Job.run_after, Job.id).limit(10)).all():
                # Reclamo atómico: solo gana quien cambia el estado.
                res = db.execute(update(Job).where(Job.id == job.id, Job.status == "queued")
                                 .values(status="running", attempts=Job.attempts + 1,
                                         lease_until=now + LEASE))
                if res.rowcount == 1:
                    db.refresh(job)
                    db.expunge(job)
                    return job
            return None

    def complete(self, job_id: int, result: dict[str, Any] | None = None) -> None:
        with self._sessions.begin() as db:
            job = db.get(Job, job_id)
            job.status, job.result, job.lease_until, job.finished_at = "done", result, None, utcnow()

    def fail(self, job_id: int, error: str) -> str:
        with self._sessions.begin() as db:
            job = db.get(Job, job_id)
            job.last_error, job.lease_until = error[:2000], None
            if job.attempts >= job.max_attempts:
                job.status, job.finished_at = "dead", utcnow()
            else:
                job.status, job.run_after = "queued", utcnow() + backoff(job.attempts)
            return job.status

    def kill(self, job_id: int) -> None:
        """Lo da por muerto sin más reintentos (error que no se arregla solo)."""
        with self._sessions.begin() as db:
            job = db.get(Job, job_id)
            job.status, job.finished_at = "dead", utcnow()

    def open_failures(self, hours: int = 48) -> list[Job]:
        """Fallos que siguen importando: de las últimas `hours` horas y sin una ejecución posterior
        correcta del mismo tipo (un fallo ya arreglado no debe seguir encendiendo la alerta)."""
        since = utcnow() - timedelta(hours=hours)
        with self._sessions() as db:
            # Se filtra en Python: SQLite guarda fechas sin zona y la comparación en SQL no es fiable.
            dead = [j for j in db.scalars(select(Job).where(Job.status == "dead").order_by(Job.id.desc()).limit(500))
                    if _aware(j.finished_at or j.created_at) >= since]
            last_ok = dict(db.execute(select(Job.kind, func.max(Job.id)).where(Job.status == "done")
                                      .group_by(Job.kind)).all())
            out = [j for j in dead if last_ok.get(j.kind, 0) < j.id]
            for j in out:
                db.expunge(j)
            return out

    def stats(self) -> dict[str, int]:
        with self._sessions() as db:
            rows = db.execute(select(Job.status, func.count()).group_by(Job.status)).all()
        out = {status: count for status, count in rows}
        out["dead_total"] = out.get("dead", 0)
        out["dead"] = len(self.open_failures())
        return out
