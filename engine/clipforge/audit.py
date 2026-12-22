"""Registro de auditoría a prueba de manipulación (cadena de hashes)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import false, select, update
from sqlalchemy.orm import Session

from .storage.models import AuditEvent, utcnow

GENESIS = "0" * 64
_SENSITIVE = ("token", "secret", "password", "key", "authorization")


def _redact(detail: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for k, v in detail.items():
        if any(s in k.lower() for s in _SENSITIVE):
            clean[k] = "[oculto]"
        elif isinstance(v, dict):
            clean[k] = _redact(v)
        else:
            clean[k] = v
    return clean


def _digest(prev: str, at: str, actor: str, action: str, detail: dict[str, Any]) -> str:
    body = json.dumps([prev, at, actor, action, detail], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def record(db: Session, actor: str, action: str, **detail: Any) -> AuditEvent:
    # Toma el turno de escritura ANTES de leer el último eslabón: dos eventos a la vez leerían el mismo
    # y la cadena se rompería sola.
    db.execute(update(AuditEvent).where(false()).values(actor=AuditEvent.actor))
    last = db.scalar(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1))
    prev = last.hash if last else GENESIS
    at = utcnow()
    clean = _redact(detail)
    event = AuditEvent(at=at, actor=actor, action=action, detail=clean, prev_hash=prev,
                       hash=_digest(prev, at.isoformat(), actor, action, clean))
    db.add(event)
    db.flush()
    return event


def verify_chain(db: Session) -> tuple[bool, int | None]:
    """Devuelve (íntegro, id del primer evento roto)."""
    prev = GENESIS
    for ev in db.scalars(select(AuditEvent).order_by(AuditEvent.id)):
        at = ev.at if ev.at.tzinfo else ev.at.replace(tzinfo=utcnow().tzinfo)
        if ev.prev_hash != prev or ev.hash != _digest(prev, at.isoformat(), ev.actor, ev.action, ev.detail):
            return False, ev.id
        prev = ev.hash
    return True, None
