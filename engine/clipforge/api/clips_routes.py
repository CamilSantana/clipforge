"""API de la fase 2: fuentes, clips, plantillas y medios firmados."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select

from ..audit import record
from ..clips import platform
from ..clips.sources import VIDEO_EXT, SourceError, normalize_url
from ..clips.templates import BUILTIN
from ..control import account_block, load_control
from ..state import AppState
from ..campaigns.compliance import check
from ..campaigns.rules import Rules
from ..storage.models import Account, Campaign, Clip, Publication, SourceVideo
from .auth import AdminDep, StateDep, ViewerDep

MEDIA_TTL = 1800  # segundos de validez de un enlace de vista previa


class SourceIn(BaseModel):
    file: str | None = Field(default=None, max_length=260)
    url: str | None = Field(default=None, max_length=2000)
    template: Literal["blur", "fill", "split"] = "blur"
    language: Literal["es", "en"] | None = None
    title: str = Field(default="", max_length=200)
    campaign_id: int | None = None

    @model_validator(mode="after")
    def _one(self) -> SourceIn:
        if bool(self.file) == bool(self.url):
            raise ValueError("Indica un archivo de la carpeta inbox o un enlace, no ambos")
        return self


class ClipPublishIn(BaseModel):
    account_id: int
    format: Literal["short", "normal", "reel"] = "short"
    title: str | None = Field(default=None, min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    campaign_id: int | None = None


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def clip_dict(c: Clip, brief: bool = False) -> dict:
    d = {"id": c.id, "source_id": c.source_id, "title": c.title, "score": c.score, "status": c.status,
         "start": c.start, "end": c.end, "template": c.template, "has_video": bool(c.video_path),
         "fix_attempts": c.fix_attempts, "created_at": _iso(c.created_at),
         "duration": (c.score_detail or {}).get("duration") or round(c.end - c.start, 2),
         "inspection_ok": (c.inspection or {}).get("ok")}
    if not brief:
        detail = dict(c.score_detail or {})
        detail.pop("keep", None)
        d.update(text=c.text, detail=detail, hook=c.hook, inspection=c.inspection,
                 cuts=len((c.score_detail or {}).get("keep", [])))
    return d


def register_clip_routes(app: FastAPI, state: AppState) -> None:
    secret = os.urandom(32)  # firma de enlaces de vista previa; cambia en cada arranque

    def sign(kind: str, cid: int, exp: int) -> str:
        return hmac.new(secret, f"{kind}:{cid}:{exp}".encode(), hashlib.sha256).hexdigest()[:40]

    @app.get("/api/templates")
    def templates(_: ViewerDep) -> list[dict]:
        return [t.public() for t in BUILTIN.values()]

    @app.get("/api/inbox")
    def inbox(st: StateDep, _: AdminDep) -> list[dict]:
        root = st.settings.inbox_dir
        files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXT]
        return [{"file": str(p.relative_to(root)).replace("\\", "/"),
                 "size_mb": round(p.stat().st_size / 1048576, 1)} for p in sorted(files)[:200]]

    @app.post("/api/sources", status_code=201)
    def add_source(body: SourceIn, st: StateDep, device: AdminDep) -> dict:
        kind = "file" if body.file else "url"
        if body.url and platform.platform_of(body.url):
            # YouTube/Twitch/Kick: solo si el brief de la campaña nombra ese canal o video.
            with st.sessions() as db:
                camp = db.get(Campaign, body.campaign_id) if body.campaign_id is not None else None
                allowed = list((camp.rules or {}).get("source_channels") or []) if camp else []
            canon = platform.canonical(body.url)
            if not canon or "video" not in canon:
                raise HTTPException(422, "Pon el enlace de un video o directo concreto; los canales del brief "
                                         "se revisan solos cada hora")

            def _matches(a: str) -> bool:
                c = platform.canonical(a)
                if not c or not canon or c["platform"] != canon["platform"]:
                    return False
                # El canal real del video se comprueba con sus metadatos al importar.
                return c.get("video") == canon["video"] or "video" not in c
            ok = any(_matches(a) for a in allowed)
            if not ok:
                raise HTTPException(422, "Ese canal o video no está autorizado en el brief de la campaña elegida")
            kind = "platform"  # canal y fechas se verifican con los datos reales al importar
        elif body.url:
            try:
                normalize_url(body.url)
            except SourceError as exc:
                raise HTTPException(422, str(exc)) from exc
        origin = body.file or body.url or ""
        with st.sessions.begin() as db:
            if body.campaign_id is not None and db.get(Campaign, body.campaign_id) is None:
                raise HTTPException(404, "Campaña inexistente")
            src = SourceVideo(kind=kind, origin=origin,
                              title=body.title or Path(origin.split("?")[0]).stem[:200],
                              language=body.language, template=body.template, campaign_id=body.campaign_id)
            db.add(src)
            db.flush()
            record(db, device.name, "source.added", source_id=src.id, kind=src.kind, template=src.template)
            sid = src.id
        job = st.queue.enqueue("source_import", {"source_id": sid}, resource="net", max_attempts=3)
        return {"source_id": sid, "job_id": job}

    @app.get("/api/sources")
    def list_sources(st: StateDep, _: ViewerDep, limit: int = 50) -> list[dict]:
        limit = max(1, min(limit, 200))
        with st.sessions() as db:
            counts = dict(db.execute(select(Clip.source_id, func.count()).group_by(Clip.source_id)).all())
            rows = db.scalars(select(SourceVideo).order_by(SourceVideo.id.desc()).limit(limit)).all()
            return [{"id": s.id, "kind": s.kind, "title": s.title, "status": s.status, "error": s.error,
                     "duration": s.duration, "language": s.language, "template": s.template,
                     "clips": counts.get(s.id, 0), "created_at": _iso(s.created_at)} for s in rows]

    @app.get("/api/clips")
    def list_clips(st: StateDep, _: ViewerDep, status: str | None = None, limit: int = 100) -> list[dict]:
        limit = max(1, min(limit, 300))
        q = select(Clip).order_by(Clip.id.desc()).limit(limit)
        if status:
            q = q.where(Clip.status == status)
        exp = int(time.time()) + MEDIA_TTL
        with st.sessions() as db:
            out = []
            for c in db.scalars(q):
                d = clip_dict(c, brief=True)
                if c.cover_path:
                    d["cover_url"] = f"/media/clip/{c.id}/cover?exp={exp}&sig={sign('cover', c.id, exp)}"
                out.append(d)
            return out

    @app.get("/api/clips/{cid}")
    def get_clip(cid: int, st: StateDep, _: ViewerDep) -> dict:
        with st.sessions() as db:
            clip = db.get(Clip, cid)
            if clip is None:
                raise HTTPException(404, "Clip inexistente")
            src = db.get(SourceVideo, clip.source_id)
            pubs = db.scalars(select(Publication).where(Publication.clip_id == cid)).all()
            out = clip_dict(clip)
            out["source"] = {"id": src.id, "title": src.title} if src else None
            out["publications"] = [{"id": p.id, "status": p.status, "url": p.url, "format": p.format}
                                   for p in pubs]
        exp = int(time.time()) + MEDIA_TTL
        if clip.video_path:
            out["video_url"] = f"/media/clip/{cid}/video?exp={exp}&sig={sign('video', cid, exp)}"
        if clip.cover_path:
            out["cover_url"] = f"/media/clip/{cid}/cover?exp={exp}&sig={sign('cover', cid, exp)}"
        return out

    @app.get("/media/clip/{cid}/{kind}")
    def media(cid: int, kind: Literal["video", "cover"], exp: int, sig: str, st: StateDep) -> FileResponse:
        # <video> e <img> no envían la cabecera Authorization: se usa un enlace firmado que caduca.
        if exp < time.time() or not hmac.compare_digest(sig, sign(kind, cid, exp)):
            raise HTTPException(403, "Enlace caducado")
        with st.sessions() as db:
            clip = db.get(Clip, cid)
        raw = (clip.video_path if kind == "video" else clip.cover_path) if clip else None
        if not raw:
            raise HTTPException(404)
        root = (st.settings.media_dir / "clips").resolve()
        path = Path(raw).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="video/mp4" if kind == "video" else "image/jpeg")

    @app.post("/api/clips/{cid}/discard")
    def discard(cid: int, st: StateDep, device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            clip = db.get(Clip, cid)
            if clip is None:
                raise HTTPException(404, "Clip inexistente")
            clip.status = "discarded"
            record(db, device.name, "clip.discarded_by_user", clip_id=cid)
        return {"ok": True}

    @app.post("/api/clips/{cid}/render", status_code=202)
    def render_candidate(cid: int, st: StateDep, device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            clip = db.get(Clip, cid)
            if clip is None:
                raise HTTPException(404, "Clip inexistente")
            if clip.status not in {"candidate", "discarded"}:
                raise HTTPException(409, "Ese clip ya está en proceso o listo")
            clip.status, clip.fix_attempts = "rendering", 0
            record(db, device.name, "clip.render_requested", clip_id=cid)
        job = st.queue.enqueue("render", {"clip_id": cid}, resource="cpu", max_attempts=3)
        return {"job_id": job}

    @app.post("/api/clips/{cid}/publish", status_code=201)
    def publish_clip(cid: int, body: ClipPublishIn, st: StateDep, device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            clip = db.get(Clip, cid)
            account = db.get(Account, body.account_id)
            if clip is None or account is None:
                raise HTTPException(404, "Clip o cuenta inexistente")
            if clip.status != "ready" or not clip.video_path:
                raise HTTPException(409, "Solo se publican clips que pasaron el inspector")
            if reason := account_block(load_control(st), account):
                raise HTTPException(409, f"Esta cuenta no puede publicar ahora: {reason}")
            if body.format == "reel" and account.platform != "instagram":
                raise HTTPException(422, "Reel solo es para Instagram")
            if body.format in {"short", "normal"} and account.platform != "youtube":
                raise HTTPException(422, "Short o normal es para YouTube")
            src = db.get(SourceVideo, clip.source_id)
            campaign_id = body.campaign_id or (src.campaign_id if src else None)
            title, description, fixed = body.title or clip.title[:100], body.description, []
            if campaign_id is not None:
                camp = db.get(Campaign, campaign_id)
                if camp is None:
                    raise HTTPException(404, "Campaña inexistente")
                verdict = check(Rules.from_dict(camp.rules), platform=account.platform, fmt=body.format,
                                duration=float((clip.score_detail or {}).get("duration") or clip.end - clip.start),
                                title=title, description=description, account_language=account.language,
                                campaign_language=camp.language)
                if not verdict.ok:
                    raise HTTPException(422, "No cumple la campaña: " + "; ".join(verdict.blocked))
                title, description, fixed = verdict.title, verdict.description, verdict.fixed
            pub = Publication(account_id=account.id, title=title, description=description,
                              video_path=clip.video_path, format=body.format, dry_run=st.settings.dry_run,
                              clip_id=cid, campaign_id=campaign_id)
            db.add(pub)
            db.flush()
            record(db, device.name, "publish.requested", publication_id=pub.id, clip_id=cid,
                   account=account.handle, format=body.format, dry_run=pub.dry_run)
            pub_id = pub.id
        job = st.queue.enqueue("publish", {"publication_id": pub_id}, resource="net")
        return {"publication_id": pub_id, "job_id": job, "dry_run": st.settings.dry_run, "fixed": fixed}
