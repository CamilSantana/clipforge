"""Busca material nuevo en los canales que autoriza cada campaña unida y lo pone en cola.

Solo campañas activas y unidas, solo los enlaces del brief y solo dentro de sus fechas.
Pocos videos por pasada para no saturar la GPU ni el disco.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from ..audit import record
from ..clips import platform
from ..control import load_control, source_in_use
from . import material
from ..state import AppState
from ..storage.models import Account, Campaign, Clip, SourceVideo

PER_CAMPAIGN = 3
# No bajar más material si la campaña ya tiene bastante esperando: ahorra disco y GPU.
MAX_READY_CLIPS = 12
MAX_SOURCES_IN_PROGRESS = 3
IN_PROGRESS = {"queued", "imported", "transcribed", "waiting_live"}


def _backlog(db, cid: int) -> tuple[int, int]:
    from sqlalchemy import func
    ready = db.scalar(select(func.count()).select_from(Clip).join(SourceVideo, SourceVideo.id == Clip.source_id)
                      .where(SourceVideo.campaign_id == cid, Clip.status == "ready")) or 0
    busy = db.scalar(select(func.count()).select_from(SourceVideo)
                     .where(SourceVideo.campaign_id == cid, SourceVideo.status.in_(IN_PROGRESS))) or 0
    return ready, busy


async def scan(state: AppState, *, extractor=platform.extract, folder_lister=material.drive_folder_videos) -> dict:
    control = load_control(state)
    with state.sessions() as db:
        accounts = db.scalars(select(Account).where(Account.status == "active")).all()
        # Sin ninguna cuenta para esa web, bajar su material solo gastaría disco y GPU.
        camps = [(c.id, dict(c.rules or {}), c.brief_text or "") for c in db.scalars(
            select(Campaign).where(Campaign.status == "active", Campaign.joined.is_(True)))
            if source_in_use(control, accounts, c.source)]
        known = {o for (o,) in db.execute(select(SourceVideo.origin))}
        backlog = {cid: _backlog(db, cid) for cid, _r, _b in camps}
    from ..cleanup import free_gb
    if free_gb(state.settings.media_dir) < state.settings.min_free_disk_gb:
        return {"added": 0, "campaigns": len(camps), "skipped": "poco espacio en disco"}
    added = 0
    full: list[int] = []
    for cid, rules, brief in camps:
        ready, busy = backlog[cid]
        if ready >= MAX_READY_CLIPS or busy >= MAX_SOURCES_IN_PROGRESS:
            full.append(cid)  # ya tiene trabajo de sobra: se baja más cuando se publique
            continue
        # 1) Material de la campaña en enlaces públicos (Drive/Dropbox/archivos).
        mat = material.material_links(brief)
        urls = list(mat["files"])
        for folder in mat["folders"]:
            try:
                urls += await folder_lister(folder)
            except Exception:  # noqa: BLE001 - una carpeta privada o caída no para el resto
                continue
        new_files = [u for u in dict.fromkeys(urls) if u not in known][:PER_CAMPAIGN]
        for url in new_files:
            added += _add(state, cid, url, "url")
            known.add(url)
        # 2) Canales/videos de plataformas que nombra el brief.
        links = rules.get("source_channels") or []
        if not links:
            continue
        found: list[str] = []
        for link in links:
            c = platform.canonical(link) or {}
            if "video" in c:
                if link not in known:
                    found.append(link)
                continue
            found += await asyncio.to_thread(platform.new_videos, link, rules, known | set(found),
                                             extractor=extractor)
        for url in found[:PER_CAMPAIGN]:
            added += _add(state, cid, url, "platform")
            known.add(url)
    return {"added": added, "campaigns": len(camps), "full": full}


def _add(state: AppState, cid: int, url: str, kind: str) -> int:
    with state.sessions.begin() as db:
        src = SourceVideo(kind=kind, origin=url, campaign_id=cid, title="")
        db.add(src)
        db.flush()
        record(db, "worker", "source.found", source_id=src.id, campaign_id=cid, kind=kind)
        sid = src.id
    state.queue.enqueue("source_import", {"source_id": sid}, resource="net", max_attempts=3)
    return 1
