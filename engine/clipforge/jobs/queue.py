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
LEASE = timedelta(minutes=15)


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

    def recover_stale(self) -> int:
        """Devuelve a la cola los trabajos que quedaron a medias."""
        now = utcnow()
        with self._sessions.begin() as db:
            rows = db.scalars(select(Job).where(Job.status == "running")).all()
            n = 0
            for job in rows:
                if _aware(job.lease_until) is None or _aware(job.lease_until) < now:
                    job.status, job.lease_until = "queued", None
                    job.last_error = "Recuperado tras un cierre inesperado"
                    n += 1
            return n

    def claim(self, resource: str) -> Job | None:
        now = utcnow()
        with self._sessions.begin() as db:
            running = db.scalar(select(func.count()).select_from(Job)
                                .where(Job.status == "running", Job.resource == resource))
            if running >= CONCURRENCY[resource]:
                return None
            candidates = db.scalars(
                select(Job).where(Job.status == "queued", Job.resource == resource)
                .order_by(Job.priority, Job.id).limit(10)
            ).all()
            for job in candidates:
                if _aware(job.run_after) > now:
                    continue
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
