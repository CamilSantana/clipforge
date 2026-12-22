"""API del centro de control: interruptores generales, ajustes por cuenta y entregas a mano."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..audit import record
from ..control import load_control, release_conflicts, save_control
from ..storage.models import Account, Campaign, Publication
from ..storage.secrets_repo import delete_secrets
from .auth import AdminDep, StateDep, ViewerDep

Topic = Literal["gaming", "streamers", "music", "sports", "film", "business", "tech", "anime", "general", "none"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # un nombre mal escrito da error, no un "guardado" falso


class ControlIn(_Strict):
    platforms: dict[Literal["youtube", "instagram"], bool] = Field(default_factory=dict)
    sources: dict[Literal["contentrewards", "clipeamos"], bool] = Field(default_factory=dict)


class AccountSettingsIn(_Strict):
    daily_cap: int | None = Field(default=None, ge=0, le=20)
    min_gap_minutes: int | None = Field(default=None, ge=30, le=1440)
    autopilot: bool | None = None
    paused: bool | None = None
    works_for: Literal["both", "contentrewards", "clipeamos"] | None = None
    language: Literal["es", "en"] | None = None
    topic: Topic | None = None

    def changes(self) -> dict:
        out = self.model_dump(exclude_none=True)
        if out.get("topic") == "none":
            out["topic"] = None
        return out


class BulkIn(_Strict):
    account_ids: list[int] = Field(min_length=1, max_length=200)
    settings: AccountSettingsIn


def register_control_routes(app: FastAPI) -> None:
    @app.get("/api/control")
    def get_control(st: StateDep, _: ViewerDep) -> dict:
        return load_control(st)

    @app.post("/api/control")
    def set_control(body: ControlIn, st: StateDep, device: AdminDep) -> dict:
        control = save_control(st, platforms=body.platforms, sources=body.sources)
        with st.sessions.begin() as db:
            record(db, device.name, "control.changed", platforms=dict(body.platforms), sources=dict(body.sources))
            released = release_conflicts(db, control, device.name)
        return {**control, "released": len(released)}

    def apply(st, device, ids: list[int], settings: AccountSettingsIn) -> dict:
        changes = settings.changes()
        if not changes:
            raise HTTPException(422, "No hay ningún cambio")
        ids = list(dict.fromkeys(ids))
        with st.sessions.begin() as db:
            accounts = db.scalars(select(Account).where(Account.id.in_(ids), Account.status != "removed")).all()
            if len(accounts) != len(ids):
                raise HTTPException(404, "Cuenta inexistente")
            for acc in accounts:
                for k, v in changes.items():
                    setattr(acc, k, v)
                record(db, device.name, "account.settings", account_id=acc.id, **changes)
        # Tras guardar, se sueltan las subidas programadas que el cambio dejó sin sentido.
        with st.sessions.begin() as db:
            released = release_conflicts(db, load_control(st), device.name, ids)
        return {"ok": True, "changed": len(ids), "released": len(released)}

    @app.post("/api/accounts/bulk")
    def bulk_settings(body: BulkIn, st: StateDep, device: AdminDep) -> dict:
        return apply(st, device, body.account_ids, body.settings)

    @app.post("/api/accounts/{aid}/settings")
    def account_settings(aid: int, body: AccountSettingsIn, st: StateDep, device: AdminDep) -> dict:
        return apply(st, device, [aid], body)

    @app.post("/api/accounts/{aid}/disconnect")
    def disconnect(aid: int, st: StateDep, device: AdminDep) -> dict:
        """Quita la cuenta de ClipForge y borra sus permisos guardados. Su historial se conserva y se puede
        volver a conectar; en YouTube o Instagram no se toca nada."""
        control = load_control(st)
        with st.sessions.begin() as db:
            acc = db.get(Account, aid)
            if acc is None or acc.status == "removed":
                raise HTTPException(404, "Cuenta inexistente")
            acc.status = "removed"
            db.flush()
            released = release_conflicts(db, control, device.name, [aid])
            delete_secrets(db, f"account:{aid}")
            record(db, device.name, "account.disconnected", account_id=aid, account=acc.handle)
        return {"ok": True, "released": len(released)}

    # ---------- entregas a mano (Clipeamos) ----------
    @app.get("/api/deliveries")
    def deliveries(st: StateDep, _: ViewerDep) -> list[dict]:
        """Clips publicados cuyo enlace falta entregar en Clipeamos, agrupados por campaña."""
        with st.sessions() as db:
            rows = db.execute(select(Publication, Account.handle, Account.platform, Campaign)
                              .join(Account, Publication.account_id == Account.id)
                              .join(Campaign, Publication.campaign_id == Campaign.id)
                              .where(Publication.status == "published", Publication.cr_status == "por_enviar")
                              .order_by(Publication.published_at)).all()
        out: dict[int, dict] = {}
        for pub, handle, platform, camp in rows:
            group = out.setdefault(camp.id, {"campaign_id": camp.id, "campaign": camp.name, "url": camp.url,
                                             "items": []})
            at = pub.published_at
            group["items"].append({
                "id": pub.id, "title": pub.title, "url": pub.url, "account": handle, "platform": platform,
                "published_at": (at if at.tzinfo else at.replace(tzinfo=UTC)).isoformat() if at else None})
        return list(out.values())

    @app.post("/api/publications/{pid}/delivered")
    def delivered(pid: int, st: StateDep, device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            pub = db.get(Publication, pid)
            if pub is None:
                raise HTTPException(404, "Publicación inexistente")
            if pub.cr_status != "por_enviar":
                raise HTTPException(409, "Esa publicación no está esperando entrega")
            pub.cr_status = "enviado"
            record(db, device.name, "clipeamos.delivered", publication_id=pid,
                   at=datetime.now(UTC).isoformat())
        return {"ok": True}
