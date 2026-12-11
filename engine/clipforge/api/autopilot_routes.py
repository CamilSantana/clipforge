"""API de la fase 4: autopiloto, agenda de publicaciones y ritmo por cuenta."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import autopilot
from ..audit import record
from ..state import AppState
from ..storage.models import Account, Clip, Publication
from ..storage.secrets_repo import get_secret
from .auth import AdminDep, StateDep, ViewerDep


class AutopilotIn(BaseModel):
    enabled: bool | None = None
    min_score: int | None = Field(default=None, ge=0, le=100)
    warmup_days: int | None = Field(default=None, ge=0, le=60)


class AccountSettingsIn(BaseModel):
    daily_cap: int | None = Field(default=None, ge=0, le=20)
    min_gap_minutes: int | None = Field(default=None, ge=30, le=1440)
    autopilot: bool | None = None
    language: Literal["es", "en"] | None = None
    topic: Literal["gaming", "streamers", "music", "sports", "film", "business", "tech", "anime", "general",
                   "none"] | None = None


def register_autopilot_routes(app: FastAPI, state: AppState) -> None:
    @app.get("/api/autopilot")
    def get_autopilot(st: StateDep, _: ViewerDep) -> dict:
        config = autopilot.load_config(st)
        now = datetime.now(UTC)
        with st.sessions() as db:
            brake = get_secret(db, st.vault, "app:autopilot", "brake") or ""
            rows = db.execute(select(Publication, Account).join(Account, Publication.account_id == Account.id)
                              .where(Publication.auto.is_(True)).order_by(Publication.id.desc()).limit(40)).all()
            agenda = [{"id": p.id, "title": p.title, "account": a.handle, "platform": a.platform,
                       "status": p.status, "scheduled_at": p.scheduled_at.isoformat() if p.scheduled_at else None,
                       "campaign_id": p.campaign_id, "clip_id": p.clip_id, "verified": p.verified, "url": p.url}
                      for p, a in rows]
            accounts = [{"id": a.id, "handle": a.handle, "platform": a.platform, "language": a.language,
                         "daily_cap": a.daily_cap, "cap_today": autopilot.warmup_cap(a, config, now),
                         "min_gap_minutes": a.min_gap_minutes, "autopilot": a.autopilot, "status": a.status,
                         "topic": a.topic}
                        for a in db.scalars(select(Account))]
            ready = db.scalar(select(Clip.id).where(Clip.status == "ready").limit(1)) is not None
        preview = [{**d, "slot": d["slot"].isoformat()} for d in autopilot.plan(st, now, config)]
        from ..campaigns.topics import TOPICS
        return {"topics": TOPICS, "config": config, "dry_run": st.settings.dry_run, "brake": [b for b in brake.split("; ") if b],
                "agenda": agenda, "accounts": accounts, "preview": preview, "has_ready": ready,
                "golden_hours": autopilot.GOLDEN, "audience_tz": autopilot.AUDIENCE_TZ}

    @app.post("/api/autopilot")
    def set_autopilot(body: AutopilotIn, st: StateDep, device: AdminDep) -> dict:
        config = autopilot.save_config(st, body.model_dump(exclude_none=True))
        with st.sessions.begin() as db:
            record(db, device.name, "autopilot.config", **body.model_dump(exclude_none=True))
        return config

    @app.post("/api/autopilot/run", status_code=202)
    def run_now(st: StateDep, _: AdminDep) -> dict:
        return {"job_id": st.queue.enqueue("autopilot", {}, resource="cpu", max_attempts=1, priority=50)}

    @app.post("/api/accounts/{aid}/settings")
    def account_settings(aid: int, body: AccountSettingsIn, st: StateDep, device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            acc = db.get(Account, aid)
            if acc is None:
                raise HTTPException(404, "Cuenta inexistente")
            for k, v in body.model_dump(exclude_none=True).items():
                setattr(acc, k, None if (k == "topic" and v == "none") else v)
            record(db, device.name, "account.settings", account_id=aid, **body.model_dump(exclude_none=True))
        return {"ok": True}

    @app.post("/api/publications/{pid}/cancel")
    def cancel(pid: int, st: StateDep, device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            pub = db.get(Publication, pid)
            if pub is None:
                raise HTTPException(404, "Publicación inexistente")
            if pub.status != "pending":
                raise HTTPException(409, "Solo se cancelan publicaciones que aún no salieron")
            pub.status = "failed"
            record(db, device.name, "publish.cancelled", publication_id=pid)
        return {"ok": True}

    @app.get("/api/earnings")
    def earnings(st: StateDep, _: ViewerDep) -> dict:
        from ..learning import earnings_summary
        return earnings_summary(st)

    @app.post("/api/report/send", status_code=202)
    def send_report(st: StateDep, _: AdminDep) -> dict:
        return {"job_id": st.queue.enqueue("report", {}, resource="net", max_attempts=2)}


class R2In(BaseModel):
    account_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    access_key: str = Field(min_length=16, max_length=128)
    secret_key: str = Field(min_length=16, max_length=128)
    bucket: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")


def register_storage_routes(app: FastAPI, state: AppState) -> None:
    import json

    from ..publishing import r2_config
    from ..storage.secrets_repo import put_secret

    @app.post("/api/storage/r2")
    def set_r2(body: R2In, st: StateDep, device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            put_secret(db, st.vault, "app:r2", "config", json.dumps(body.model_dump()))
            record(db, device.name, "storage.r2_set", bucket=body.bucket)
        return {"configured": True}

    @app.get("/api/storage/r2")
    def get_r2(st: StateDep, _: AdminDep) -> dict:
        cfg = r2_config(st)
        return {"configured": cfg is not None, "bucket": cfg.bucket if cfg else None}
