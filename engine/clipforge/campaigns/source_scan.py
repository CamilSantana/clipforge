"""Busca material nuevo en los canales que autoriza cada campaña unida y lo pone en cola.

Solo campañas activas y unidas, solo los enlaces del brief y solo dentro de sus fechas.
Pocos videos por pasada para no saturar la GPU ni el disco.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from ..audit import record
from ..clips import platform
from ..state import AppState
from ..storage.models import Campaign, SourceVideo

PER_CAMPAIGN = 3


async def scan(state: AppState, *, extractor=platform.extract) -> dict:
    with state.sessions() as db:
        camps = [(c.id, dict(c.rules or {})) for c in db.scalars(
            select(Campaign).where(Campaign.status == "active", Campaign.joined.is_(True)))]
        known = {o for (o,) in db.execute(select(SourceVideo.origin))}
    added = 0
    for cid, rules in camps:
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
            with state.sessions.begin() as db:
                src = SourceVideo(kind="platform", origin=url, campaign_id=cid, title="")
                db.add(src)
                db.flush()
                record(db, "worker", "source.found", source_id=src.id, campaign_id=cid)
                sid = src.id
            known.add(url)
            state.queue.enqueue("source_import", {"source_id": sid}, resource="net", max_attempts=3)
            added += 1
    return {"added": added, "campaigns": len(camps)}
