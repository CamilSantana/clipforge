"""Centro de control: en qué plataformas se sube, para quién trabaja cada cuenta y qué está en pausa.

Hay dos niveles, y manda siempre el más restrictivo:
- Interruptores generales: YouTube / Instagram y Content Rewards / Clipeamos, encendidos o apagados.
- Por cuenta: `works_for` ("contentrewards", "clipeamos" o "both") y `paused`.

Las campañas añadidas a mano no son de ninguna de las dos webs, así que sirven a cualquier cuenta.
Cuando un cambio deja sin sentido una subida ya programada, la subida se suelta ("released") y su clip
vuelve a estar libre: el autopiloto lo reasigna en su siguiente vuelta.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import record
from .state import AppState
from .storage.models import Account, Campaign, Job, Publication
from .storage.secrets_repo import get_secret, put_secret

PLATFORMS = {"youtube": "YouTube", "instagram": "Instagram"}
SOURCES = {"contentrewards": "Content Rewards", "clipeamos": "Clipeamos"}
BOTH = "both"
DEFAULTS = {"platforms": dict.fromkeys(PLATFORMS, True), "sources": dict.fromkeys(SOURCES, True), "paused": False}

# Estados de una publicación que no llegó a salir: no ocupan cupo ni reservan el clip.
NOT_OUT = ("failed", "cancelled", "released")
# Margen para que el trabajo de una subida recién creada aparezca en la cola.
STUCK_AFTER = timedelta(minutes=30)


def load_control(state: AppState) -> dict:
    with state.sessions() as db:
        raw = get_secret(db, state.vault, "app:control", "config")
    saved = json.loads(raw) if raw else {}
    return {"platforms": {**DEFAULTS["platforms"], **saved.get("platforms", {})},
            "sources": {**DEFAULTS["sources"], **saved.get("sources", {})},
            "paused": bool(saved.get("paused", False))}


def save_control(state: AppState, *, platforms: dict[str, bool] | None = None,
                 sources: dict[str, bool] | None = None, paused: bool | None = None) -> dict:
    control = load_control(state)
    control["platforms"].update({k: bool(v) for k, v in (platforms or {}).items() if k in PLATFORMS})
    control["sources"].update({k: bool(v) for k, v in (sources or {}).items() if k in SOURCES})
    if paused is not None:
        control["paused"] = paused
    with state.sessions.begin() as db:
        put_secret(db, state.vault, "app:control", "config", json.dumps(control))
    return control


def works_for(acc: Account) -> str:
    return acc.works_for or BOTH


def account_block(control: dict, acc: Account) -> str | None:
    """Por qué esta cuenta no puede publicar nada ahora mismo (None = puede)."""
    if acc.status == "removed":
        return "Cuenta desconectada"
    if acc.status != "active":
        return "Hay que volver a conectarla"
    if acc.paused:
        return "La pausaste tú"
    if not control["platforms"].get(acc.platform, False):
        return f"{PLATFORMS.get(acc.platform, acc.platform)} está apagado en el centro de control"
    return None


def source_allowed(control: dict, acc: Account, source: str | None) -> bool:
    """¿Esta cuenta puede trabajar campañas de esa web? (sin campaña o añadida a mano: siempre)."""
    if source not in SOURCES:
        return True
    return bool(control["sources"].get(source, False)) and works_for(acc) in (BOTH, source)


def assigned_topics(control: dict, accounts: Iterable[Account], source: str | None) -> set[str]:
    """Temas con canal propio para esa web. Los demás temas van a los canales "General"."""
    return {a.topic for a in accounts if a.topic and source_allowed(control, a, source)}


def source_in_use(control: dict, accounts: Iterable[Account], source: str | None) -> bool:
    """¿Merece la pena trabajar las campañas de esa web? (encendida y con alguna cuenta para ella)."""
    if source not in SOURCES:
        return True
    if not control["sources"].get(source, False):
        return False
    accounts = list(accounts)
    return not accounts or any(source_allowed(control, a, source) for a in accounts)


def release_conflicts(db: Session, control: dict, actor: str, account_ids: Iterable[int] | None = None) -> list[int]:
    """Suelta las subidas pendientes que ya no cumplen el control. Devuelve sus ids."""
    query = (select(Publication, Account, Campaign.source).join(Account, Publication.account_id == Account.id)
             .outerjoin(Campaign, Publication.campaign_id == Campaign.id).where(Publication.status == "pending"))
    if account_ids is not None:
        query = query.where(Publication.account_id.in_(list(account_ids)))
    out = []
    for pub, acc, source in db.execute(query).all():
        reason = account_block(control, acc)
        if reason is None and not source_allowed(control, acc, source):
            reason = f"La cuenta ya no trabaja para {SOURCES.get(source, source)}"
        if reason is None:
            continue
        pub.status = "released"
        record(db, actor, "publish.released", publication_id=pub.id, reason=reason)
        out.append(pub.id)
    return out


def release_stuck(state: AppState, now: datetime | None = None) -> list[int]:
    """Subidas "pendientes" cuyo trabajo ya no existe (murió o nunca se encoló): bloqueaban para siempre
    su clip y el hueco de su cuenta."""
    now = now or datetime.now(UTC)
    with state.sessions.begin() as db:
        pending = db.scalars(select(Publication).where(Publication.status == "pending")).all()
        if not pending:
            return []
        live = {(j.payload or {}).get("publication_id") for j in db.scalars(
            select(Job).where(Job.kind == "publish", Job.status.in_(["queued", "running"])))}
        out = []
        for pub in pending:
            due = max(filter(None, (pub.scheduled_at, pub.created_at)), key=_aware)
            if pub.id in live or _aware(due) > now - STUCK_AFTER:
                continue
            # Si la subida llegó a empezar, quizá esté en la plataforma: "failed" impide repetirla ahí.
            pub.status = "failed" if pub.upload_started_at else "released"
            record(db, "autopilot", "publish.released", publication_id=pub.id, reason="su trabajo ya no existe")
            out.append(pub.id)
    return out


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
