"""Seguridad de la API: cabecera Host, origen y token por dispositivo."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select

from ..security.session import hash_token
from ..state import AppState
from ..storage.models import Device, utcnow


def get_state(request: Request) -> AppState:
    return request.app.state.cf


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta el token del dispositivo")
    return token.strip()


def current_device(request: Request, state: Annotated[AppState, Depends(get_state)]) -> Device:
    token_hash = hash_token(_bearer(request))
    with state.sessions.begin() as db:
        device = db.scalar(select(Device).where(Device.token_hash == token_hash))
        if device is None or device.revoked:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token no válido")
        device.last_seen_at = utcnow()
        db.flush()
        db.expunge(device)
        return device


def require_viewer(device: Annotated[Device, Depends(current_device)]) -> Device:
    return device


def require_admin(device: Annotated[Device, Depends(current_device)]) -> Device:
    if device.scope != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Este dispositivo solo puede ver")
    return device


StateDep = Annotated[AppState, Depends(get_state)]
ViewerDep = Annotated[Device, Depends(require_viewer)]
AdminDep = Annotated[Device, Depends(require_admin)]
