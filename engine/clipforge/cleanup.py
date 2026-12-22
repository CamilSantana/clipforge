"""Limpieza del disco: borra los archivos de video que ya no sirven. Las filas de la base se quedan.

Qué se borra (solo dentro de la carpeta media de ClipForge):
- Clips descartados: a las 24 h.
- Clips ya publicados: a los 3 días de la última publicación (ya están en YouTube/Instagram).
- Clips listos que nadie usó: a los 21 días o si su campaña ya no está activa (pasan a "expired").
- Videos fuente: 6 h después de terminar de cortarlos (o si su campaña ya no está activa).
- Archivos sueltos que ninguna fila usa, con más de 2 días.
- Carpetas temporales de render que quedaron colgadas (cf-render-*, cf-cover-*, cf-eye-*), con más de 1 día.

Nunca se borra un clip con una publicación pendiente ni algo que se esté procesando.
Si queda poco espacio libre, los plazos se acortan (modo apretado).
"""

from __future__ import annotations

import logging
import re
import shutil
import os
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select

from .storage.models import BudgetSnapshot, Campaign, Clip, Job, Publication, SourceVideo

log = logging.getLogger(__name__)

LOW_FREE_GB = 25.0  # por debajo de esto, modo apretado
BUSY_SOURCE = {"queued", "importing", "imported", "transcribed", "waiting_live", "transcribing", "analyzing"}
BUSY_CLIP = {"candidate", "rendering", "inspecting"}
TMP_PREFIXES = ("cf-render-", "cf-cover-", "cf-eye-")


@dataclass
class Report:
    freed_bytes: int = 0
    files: int = 0
    tight: bool = False
    free_gb: float = 0.0
    details: dict[str, int] = field(default_factory=dict)

    def add(self, what: str, size: int) -> None:
        self.freed_bytes += size
        self.files += 1
        self.details[what] = self.details.get(what, 0) + 1

    def to_dict(self) -> dict:
        return {"freed_mb": round(self.freed_bytes / 1024**2, 1), "files": self.files, "tight": self.tight,
                "free_gb": round(self.free_gb, 1), "details": self.details}


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _safe_delete(path: Path, media: Path, report: Report, what: str) -> bool:
    try:
        p = path.resolve()
        if not p.is_relative_to(media) or not p.is_file():
            return False
        size = p.stat().st_size
        p.unlink()
        report.add(what, size)
        return True
    except OSError as exc:
        log.warning("No se pudo borrar %s: %s", path, exc)
        return False


def _clip_files(clips_dir: Path, clip_id: int) -> list[Path]:
    pat = re.compile(rf"^clip-{clip_id}(?:[.\-_].*)?$")
    return [p for p in clips_dir.glob(f"clip-{clip_id}*") if pat.match(p.name)]


def _key(path) -> str:
    """Clave para comparar rutas en Windows: sin mayúsculas/minúsculas y absoluta."""
    try:
        return os.path.normcase(os.path.abspath(str(Path(path).resolve())))
    except OSError:
        return os.path.normcase(os.path.abspath(str(path)))


def free_gb(path: Path) -> float:
    try:
        return shutil.disk_usage(path).free / 1024**3
    except OSError:
        return 999.0


def _prune_rows(state, now: datetime, report: Report) -> None:
    """Historial que ya nadie lee: sin esto la base crece miles de filas al día y el dashboard se arrastra."""
    with state.sessions.begin() as db:
        jobs = db.execute(delete(Job).where(Job.status == "done", Job.finished_at < now - timedelta(days=14)))
        snaps = db.execute(delete(BudgetSnapshot).where(BudgetSnapshot.at < now - timedelta(days=7)))
        if jobs.rowcount or snaps.rowcount:
            report.details["rows"] = jobs.rowcount + snaps.rowcount


def run_cleanup(state, now: datetime | None = None, *, tmp_dir: Path | None = None) -> Report:
    now = now or datetime.now(UTC)
    s = state.settings
    media = s.media_dir.resolve()
    clips_dir = media / "clips"
    report = Report(free_gb=free_gb(media))
    report.tight = report.free_gb < LOW_FREE_GB
    k = 0.25 if report.tight else 1.0
    keep_discarded = timedelta(hours=24 * k)
    keep_published = timedelta(days=3 * k)
    keep_ready = timedelta(days=21 * (0.5 if report.tight else 1))
    keep_source = timedelta(hours=6 * k)  # ya cortado: el video fuente no hace falta

    referenced: set[str] = set()
    with state.sessions.begin() as db:
        active = {c.id for c in db.scalars(select(Campaign).where(Campaign.status == "active"))}
        pending_clip_ids = {p.clip_id for p in db.scalars(select(Publication).where(
            Publication.status == "pending")) if p.clip_id}
        last_pub: dict[int, datetime] = {}
        for p in db.scalars(select(Publication).where(Publication.status.in_(["published", "simulated"]))):
            if p.clip_id and p.published_at:
                t = _aware(p.published_at)
                last_pub[p.clip_id] = max(last_pub.get(p.clip_id, t), t)
        sources = {sv.id: sv for sv in db.scalars(select(SourceVideo))}
        busy_sources: set[int] = set()

        for clip in db.scalars(select(Clip)):
            src = sources.get(clip.source_id)
            camp_ok = src is None or src.campaign_id is None or src.campaign_id in active
            created = _aware(clip.created_at) or now
            if clip.status in BUSY_CLIP:
                busy_sources.add(clip.source_id)
            drop = False
            if clip.id in pending_clip_ids or clip.status in BUSY_CLIP:
                drop = False
            elif clip.status == "discarded":
                drop = now - created >= keep_discarded
            elif clip.status == "published":
                drop = now - last_pub.get(clip.id, created) >= keep_published
            elif clip.status == "ready" and (not camp_ok or now - created >= keep_ready):
                clip.status = "expired"
                drop = True
            elif clip.status == "expired":
                drop = True
            if drop:
                for f in _clip_files(clips_dir, clip.id):
                    _safe_delete(f, media, report, clip.status)
                clip.video_path = None
                clip.cover_path = None
            else:
                for f in (clip.video_path, clip.cover_path):
                    if f:
                        referenced.add(_key(Path(f)))
                for f in _clip_files(clips_dir, clip.id):
                    referenced.add(_key(f))

        for sv in sources.values():
            if not sv.path:
                continue
            p = Path(sv.path)
            camp_ok = sv.campaign_id is None or sv.campaign_id in active
            created = _aware(sv.created_at) or now
            done = sv.status not in BUSY_SOURCE and sv.id not in busy_sources
            if done and (not camp_ok or now - created >= keep_source):
                _safe_delete(p, media, report, "source")
                tj = p.with_suffix(".transcript.json")
                if tj.exists():
                    _safe_delete(tj, media, report, "source")
                sv.path = None
                # Sin el video original ya no se pueden editar sus candidatos.
                for c in db.scalars(select(Clip).where(Clip.source_id == sv.id, Clip.status == "candidate")):
                    c.status = "expired"
            else:
                referenced.add(_key(p))
                referenced.add(_key(p.with_suffix(".transcript.json")))

    _prune_rows(state, now, report)

    ref_names = {k.rsplit(os.sep, 1)[-1].lower() for k in referenced}
    # Sueltos: archivos de media que nadie usa (restos de reintentos, zips a medias...).
    cutoff = time.time() - 2 * 86400 * k
    for sub in ("sources", "clips"):
        d = media / sub
        if not d.is_dir():
            continue
        for f in d.rglob("*"):
            try:
                if (f.is_file() and _key(f) not in referenced and f.name.lower() not in ref_names
                        and f.stat().st_mtime < cutoff):
                    _safe_delete(f, media, report, "orphan")
            except OSError:
                pass

    # Temporales colgados de render/inspección.
    tmp = tmp_dir or Path(tempfile.gettempdir())
    old = time.time() - 86400
    for d in tmp.glob("cf-*"):
        try:
            if d.is_dir() and d.name.startswith(TMP_PREFIXES) and d.stat().st_mtime < old:
                size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                shutil.rmtree(d, ignore_errors=True)
                report.add("tmp", size)
        except OSError:
            pass

    report.free_gb = free_gb(media)
    return report
