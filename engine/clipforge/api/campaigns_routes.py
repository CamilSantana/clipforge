"""API de la fase 3: radar de campañas, briefs, rechazos y tendencias."""

from __future__ import annotations

import json
import statistics
from datetime import datetime
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..audit import record
from ..campaigns import radar, trends
from ..campaigns.manual import manual_hash, manual_pending, manual_rules
from ..campaigns.compliance import check
from ..campaigns.rules import Rules
from ..campaigns.sync import learn_from_rejection, read_rules, upsert_campaign
from ..state import AppState
from ..storage.models import Account, BudgetSnapshot, Campaign, Publication, Rejection
from ..storage.secrets_repo import get_secret, put_secret
from .auth import AdminDep, StateDep, ViewerDep

Platform = Literal["youtube", "instagram", "tiktok", "x"]


class CampaignIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    url: str | None = Field(default=None, max_length=500)
    source: Literal["manual", "contentrewards", "clipeamos"] = "manual"
    platforms: list[Platform] = Field(default_factory=list, max_length=4)
    cpm: dict[Platform, float] = Field(default_factory=dict)
    max_per_clip: float | None = Field(default=None, ge=0, le=100000)
    min_views: int | None = Field(default=None, ge=0, le=10**8)
    budget_total: float | None = Field(default=None, ge=0, le=10**8)
    budget_spent: float | None = Field(default=None, ge=0, le=10**8)
    language: Literal["es", "en"] | None = None
    brief: str = Field(default="", max_length=20000)


class BriefIn(BaseModel):
    brief: str = Field(min_length=1, max_length=20000)


class TopicIn(BaseModel):
    topic: str = Field(max_length=16)


class ManualAckIn(BaseModel):
    done: bool


class BudgetIn(BaseModel):
    budget_spent: float = Field(ge=0, le=10**8)
    budget_total: float | None = Field(default=None, ge=0, le=10**8)


class RejectionIn(BaseModel):
    reason: str = Field(min_length=2, max_length=2000)
    clip_id: int | None = None


class CheckIn(BaseModel):
    clip_id: int
    account_id: int
    format: Literal["short", "normal", "reel"] = "short"
    title: str | None = Field(default=None, max_length=100)
    description: str = Field(default="", max_length=5000)


class KeywordsIn(BaseModel):
    keywords: list[str] = Field(default_factory=list, max_length=12)
    language: Literal["es", "en"] = "es"


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


median_views = radar.median_views


def campaign_dict(c: Campaign, rank: dict | None = None, full: bool = False) -> dict:
    d = {"id": c.id, "source": c.source, "name": c.name, "url": c.url, "status": c.status, "joined": c.joined,
         "platforms": c.platforms, "cpm": c.cpm, "max_per_clip": c.max_per_clip, "min_views": c.min_views,
         "budget_total": c.budget_total, "budget_spent": c.budget_spent, "language": c.language,
         "topic": c.topic,
         "deadline": _iso(c.deadline), "updated_at": _iso(c.updated_at), "rules": c.rules, "rank": rank}
    tasks = manual_rules(c.rules, c.brief_text or "")
    d["manual_rules"] = tasks
    d["manual_pending"] = bool(manual_pending(c.rules, c.brief_text or ""))
    if full:
        d["brief"] = c.brief_text
    return d


def register_campaign_routes(app: FastAPI, state: AppState, ai, mcp, notify) -> None:
    def ranked(db) -> list[dict]:
        medians = median_views(db)
        mine = {a.platform for a in db.scalars(select(Account).where(Account.status == "active"))}
        out = []
        for c in db.scalars(select(Campaign)):
            snaps = [(s.at, s.spent) for s in db.scalars(
                select(BudgetSnapshot).where(BudgetSnapshot.campaign_id == c.id).order_by(BudgetSnapshot.at))]
            rank = radar.rank_campaign(campaign_dict(c) | {"deadline": c.deadline}, medians, mine, snaps)
            out.append(campaign_dict(c, rank))
        out.sort(key=lambda d: (d["rank"]["score"], d["rank"]["potential_per_clip"]), reverse=True)
        return out

    @app.get("/api/campaigns")
    def list_campaigns(st: StateDep, _: ViewerDep) -> dict:
        with st.sessions() as db:
            return {"campaigns": ranked(db), "clipeamos_connected": mcp.connected(),
                    "medians": median_views(db) or {"prior": radar.PRIOR_MEDIAN_VIEWS}}

    @app.get("/api/campaigns/{cid}")
    def get_campaign(cid: int, st: StateDep, _: ViewerDep) -> dict:
        with st.sessions() as db:
            c = db.get(Campaign, cid)
            if c is None:
                raise HTTPException(404, "Campaña inexistente")
            rank = next((r["rank"] for r in ranked(db) if r["id"] == cid), None)
            out = campaign_dict(c, rank, full=True)
            out["rejections"] = [{"reason": r.reason, "rule": r.rule, "at": _iso(r.at), "clip_id": r.clip_id}
                                 for r in db.scalars(select(Rejection).where(Rejection.campaign_id == cid)
                                                     .order_by(Rejection.id.desc()).limit(30))]
        return out

    @app.post("/api/campaigns", status_code=201)
    async def add_campaign(body: CampaignIn, st: StateDep, device: AdminDep) -> dict:
        if body.url and not body.url.startswith("https://"):
            raise HTTPException(422, "El enlace debe ser https")
        data = body.model_dump()
        brief = data.pop("brief")
        source = data.pop("source")
        data["external_id"] = f"{source}:{body.name.strip().lower()}"[:128]
        data["cpm"] = {k: float(v) for k, v in data["cpm"].items()}
        data["platforms"] = list(dict.fromkeys(data["platforms"] or list(data["cpm"].keys())))
        data["status"] = "active"
        data["brief"] = brief
        cid, _ = await upsert_campaign(st, source, data, ai)
        with st.sessions.begin() as db:
            record(db, device.name, "campaign.added", campaign_id=cid, source=source)
        return {"id": cid}

    @app.post("/api/campaigns/{cid}/brief")
    async def set_brief(cid: int, body: BriefIn, st: StateDep, device: AdminDep) -> dict:
        with st.sessions() as db:
            c = db.get(Campaign, cid)
            if c is None:
                raise HTTPException(404, "Campaña inexistente")
            data = {"external_id": c.external_id, "name": c.name, "brief": body.brief}
            source = c.source
        await upsert_campaign(st, source, data, ai, notify, force_rules=True)  # releer aunque el texto no cambie
        with st.sessions.begin() as db:
            record(db, device.name, "campaign.brief_set", campaign_id=cid)
            return {"rules": db.get(Campaign, cid).rules}

    @app.post("/api/campaigns/{cid}/topic")
    def set_topic(cid: int, body: TopicIn, st: StateDep, device: AdminDep) -> dict:
        from ..campaigns.topics import TOPICS
        if body.topic not in TOPICS:
            raise HTTPException(422, "Tema desconocido")
        with st.sessions.begin() as db:
            c = db.get(Campaign, cid)
            if c is None:
                raise HTTPException(404, "Campaña inexistente")
            c.topic = body.topic
            c.raw = {**(c.raw or {}), "topic_manual": True}
            record(db, device.name, "campaign.topic", campaign_id=cid, topic=body.topic)
        return {"ok": True, "topic": body.topic}

    @app.post("/api/campaigns/{cid}/manual-ack")
    def manual_ack(cid: int, body: ManualAckIn, st: StateDep, device: AdminDep) -> dict:
        """limo confirma que hizo las tareas que ClipForge no puede hacer sola."""
        with st.sessions.begin() as db:
            c = db.get(Campaign, cid)
            if c is None:
                raise HTTPException(404, "Campaña inexistente")
            rules = dict(c.rules or {})
            tasks = manual_rules(rules, c.brief_text or "")
            if body.done and tasks:
                rules["manual_ack"] = manual_hash(tasks)
            else:
                rules.pop("manual_ack", None)
            c.rules = rules
            record(db, device.name, "campaign.manual_ack", campaign_id=cid, done=body.done, tasks=len(tasks))
            return {"manual_pending": bool(manual_pending(rules, c.brief_text or ""))}

    @app.post("/api/campaigns/{cid}/budget")
    def set_budget(cid: int, body: BudgetIn, st: StateDep, _: AdminDep) -> dict:
        with st.sessions.begin() as db:
            c = db.get(Campaign, cid)
            if c is None:
                raise HTTPException(404, "Campaña inexistente")
            c.budget_spent = body.budget_spent
            if body.budget_total is not None:
                c.budget_total = body.budget_total
            db.add(BudgetSnapshot(campaign_id=cid, spent=body.budget_spent))
        return {"ok": True}

    @app.post("/api/campaigns/{cid}/rejections", status_code=201)
    def add_rejection(cid: int, body: RejectionIn, st: StateDep, _: AdminDep) -> dict:
        with st.sessions() as db:
            if db.get(Campaign, cid) is None:
                raise HTTPException(404, "Campaña inexistente")
        return learn_from_rejection(st, cid, body.clip_id, body.reason)

    @app.post("/api/campaigns/{cid}/check")
    def check_clip(cid: int, body: CheckIn, st: StateDep, _: AdminDep) -> dict:
        from ..storage.models import Clip
        with st.sessions() as db:
            c, clip, acc = db.get(Campaign, cid), db.get(Clip, body.clip_id), db.get(Account, body.account_id)
            if not (c and clip and acc):
                raise HTTPException(404, "Campaña, clip o cuenta inexistente")
            v = check(Rules.from_dict(c.rules), platform=acc.platform, fmt=body.format,
                      duration=float((clip.score_detail or {}).get("duration") or clip.end - clip.start),
                      title=body.title or clip.title, description=body.description,
                      account_language=acc.language, campaign_language=c.language)
        return v.__dict__

    @app.post("/api/campaigns/{cid}/{action}")
    def campaign_action(cid: int, action: Literal["join", "leave", "pause", "resume"], st: StateDep,
                        device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            c = db.get(Campaign, cid)
            if c is None:
                raise HTTPException(404, "Campaña inexistente")
            if action in {"join", "leave"}:
                c.joined = action == "join"
            elif c.status == "excluded":
                raise HTTPException(409, "Campaña fuera de alcance (no es de clipping)")
            else:
                c.status = "paused" if action == "pause" else "active"
            record(db, device.name, f"campaign.{action}", campaign_id=cid)
            joined_cr = action == "join" and c.source == "contentrewards"
        if joined_cr:  # leer ya el brief completo y los recursos con tu sesión
            st.queue.enqueue("cr_briefs", {}, resource="net", max_attempts=2, priority=60)
        return {"ok": True}

    @app.post("/api/campaigns/sync", status_code=202)
    def sync_now(st: StateDep, device: AdminDep) -> dict:
        # Content Rewards se lee siempre; Clipeamos solo si está conectado.
        job = st.queue.enqueue("campaigns_sync", {}, resource="net", max_attempts=3)
        return {"job_id": job}

    @app.post("/api/connect/clipeamos")
    async def connect_clipeamos(st: StateDep, _: AdminDep) -> dict:
        try:
            url = await mcp.start(f"http://127.0.0.1:{st.settings.port}/oauth/callback/clipeamos")
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(409, f"No se pudo iniciar la conexión: {exc}") from exc
        return {"url": url}

    # ---------- tendencias ----------
    @app.get("/api/trends")
    def get_trends(st: StateDep, _: ViewerDep) -> dict:
        with st.sessions() as db:
            kw = get_secret(db, st.vault, "app:trends", "keywords")
            return {"genes": trends.summary(db), "settings": json.loads(kw) if kw else {"keywords": [], "language": "es"},
                    "controllable": trends.CONTROLLABLE, "explore": trends.EXPLORE}

    @app.post("/api/trends/settings")
    def trends_settings(body: KeywordsIn, st: StateDep, device: AdminDep) -> dict:
        clean = [k.strip()[:60] for k in body.keywords if k.strip()]
        with st.sessions.begin() as db:
            put_secret(db, st.vault, "app:trends", "keywords", json.dumps({"keywords": clean, "language": body.language}))
            record(db, device.name, "trends.settings", keywords=len(clean))
        return {"keywords": clean}

    @app.post("/api/trends/scan", status_code=202)
    def trends_scan(st: StateDep, _: AdminDep) -> dict:
        return {"job_id": st.queue.enqueue("trends_scan", {}, resource="net", max_attempts=2)}
