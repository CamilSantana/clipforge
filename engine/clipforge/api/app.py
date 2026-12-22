"""API local del motor. Solo escucha en 127.0.0.1."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import __version__
from ..audit import record, verify_chain
from ..backup import create_backup, new_backup_key
from ..notify import Notifier
from ..storage.secrets_repo import get_secret, put_secret
from ..config import Settings
from ..control import account_block, load_control, save_control
from ..oauth import PROVIDERS, OAuthError, OAuthManager
from ..publishing import make_publish_dead_hook, make_publish_handler, make_verify_handler, resolve_media_path
from ..security.keys import is_production_grade
from ..security.session import hash_token, new_token, write_local_token
from ..state import AppState
from ..storage.models import Account, AuditEvent, Device, Job, Publication
from ..clips.pipeline import make_clip_handlers
from ..storage.models import Clip, SourceVideo
from .auth import AdminDep, StateDep, ViewerDep
from .autopilot_routes import register_autopilot_routes, register_storage_routes
from .campaigns_routes import register_campaign_routes
from .control_routes import register_control_routes
from .clips_routes import register_clip_routes
from ..campaigns.mcp_client import McpConnector, McpError
from ..clips.llm import LocalAI

log = logging.getLogger("clipforge.api")
DESKTOP_DEVICE = "Escritorio (Fenrir)"


class PublishIn(BaseModel):
    account_id: int
    video: str = Field(min_length=1, max_length=260)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    format: Literal["short", "normal", "reel"] = "short"


class ClientIn(BaseModel):
    client_id: str = Field(min_length=5, max_length=300)
    client_secret: str = Field(default="", max_length=300)  # vacío = conservar la guardada
    config_id: str = Field(default="", max_length=40, pattern=r"^[0-9]*$")


class CRExploreIn(BaseModel):
    url: str = Field(max_length=500)
    click_text: str | None = Field(default=None, max_length=60)


class CRConsentIn(BaseModel):
    accept_requirements: bool


class TelegramIn(BaseModel):
    bot_token: str = Field(min_length=20, max_length=100)
    chat_id: str = Field(min_length=1, max_length=20)


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def bootstrap_desktop_token(state: AppState) -> str:
    """Llave de la app de escritorio. Es estable entre arranques (se guarda cifrada
    en la bóveda) y se copia al archivo session.token, solo legible por el usuario."""
    with state.sessions.begin() as db:
        token = get_secret(db, state.vault, "app:desktop", "token")
        if not token:
            token = new_token()
            put_secret(db, state.vault, "app:desktop", "token", token)
        device = db.scalar(select(Device).where(Device.name == DESKTOP_DEVICE))
        if device is None:
            db.add(Device(name=DESKTOP_DEVICE, token_hash=hash_token(token), scope="admin"))
        else:
            device.token_hash, device.revoked = hash_token(token), False
        record(db, "system", "engine.start", version=__version__, dry_run=state.settings.dry_run)
    write_local_token(state.settings.session_file, token)
    return token


def create_app(settings: Settings | None = None, *, start_worker: bool = True,
               clip_deps: dict | None = None) -> FastAPI:
    settings = settings or Settings()
    state = AppState.build(settings)
    state.worker.paused = load_control(state)["paused"]  # la pausa sobrevive a un reinicio
    notifier = Notifier(state)
    state.worker.register("publish", make_publish_handler(state, notify=notifier.send))
    state.worker.on_dead["publish"] = make_publish_dead_hook(state)
    clip_deps = dict(clip_deps or {})
    ai = clip_deps.get("ai") or LocalAI(settings.ollama_url, settings.llm_model, settings.vision_model)
    clip_deps["ai"] = ai
    mcp = clip_deps.pop("mcp", None) or McpConnector(state, settings.clipeamos_mcp_url)
    for kind, handler in make_clip_handlers(state, notifier.send, **clip_deps).items():
        state.worker.register(kind, handler)

    from ..campaigns import trends as _trends
    from ..campaigns.sync import sync_clipeamos, sync_contentrewards
    from ..publishers import youtube as _yt

    async def campaigns_sync(_: dict) -> dict:
        # Cada fuente por separado: si una falla, la otra sigue.
        out: dict = {}
        if mcp.connected():
            try:
                out["clipeamos"] = await sync_clipeamos(state, mcp, ai, notifier.send)
            except Exception as exc:  # noqa: BLE001
                log.warning("Sync Clipeamos falló: %s", exc)
                out["clipeamos"] = {"error": str(exc)[:300]}
        try:
            out["contentrewards"] = await sync_contentrewards(state, ai, notifier.send)
        except Exception as exc:  # noqa: BLE001
            log.warning("Sync Content Rewards falló: %s", exc)
            out["contentrewards"] = {"error": str(exc)[:300]}
        return out

    async def trends_scan(_: dict) -> dict:
        import json as _json
        import httpx as _httpx
        with state.sessions() as db:
            raw = get_secret(db, state.vault, "app:trends", "keywords")
            acc = db.scalar(select(Account).where(Account.platform == "youtube", Account.status == "active"))
            cid = get_secret(db, state.vault, "app:youtube", "client_id")
            sec = get_secret(db, state.vault, "app:youtube", "client_secret")
            refresh = get_secret(db, state.vault, f"account:{acc.id}", "refresh_token") if acc else None
        conf = _json.loads(raw) if raw else {}
        if not conf.get("keywords") or not (cid and sec and refresh):
            return {"skipped": "faltan palabras clave o una cuenta de YouTube conectada"}
        async with _httpx.AsyncClient(timeout=30) as http:
            token = await _yt.access_token(http, cid, sec, refresh)
            total = 0
            for kw in conf["keywords"][:6]:
                videos = await _trends.fetch_trending(http, token, kw, conf.get("language", "es"))
                with state.sessions.begin() as db:
                    _trends.learn_trends(db, videos, f"tendencia:{kw.lower()[:40]}")
                total += len(videos)
        with state.sessions.begin() as db:
            record(db, "worker", "trends.scanned", videos=total, keywords=len(conf["keywords"][:6]))
        return {"videos": total}

    from .. import autopilot as _ap

    async def autopilot_tick(_: dict) -> dict:
        return await _ap.tick(state, notifier.send)

    from .. import learning as _learning

    async def weekly_report(_: dict) -> dict:
        sent = await notifier.send(_learning.weekly_report_text(state))
        return {"sent": sent}

    state.worker.register("metrics", _learning.make_metrics_handler(state))
    state.worker.register("report", weekly_report)
    state.worker.register("verify_upload", make_verify_handler(state))
    state.worker.register("autopilot", autopilot_tick)
    state.worker.register("campaigns_sync", campaigns_sync)
    state.worker.register("trends_scan", trends_scan)

    # --- Enviador de Content Rewards ---
    from ..campaigns import cr_submitter as _cr

    state.worker.register("cr_submit", _cr.make_cr_handler(state, notifier.send))

    # --- Material de canales/directos que autoriza cada campaña (decisión de limo 2026-12-11) ---
    from ..campaigns import source_scan as _scan

    async def sources_scan(_: dict) -> dict:
        return await _scan.scan(state)

    state.worker.register("sources_scan", sources_scan)

    from ..campaigns.sync import detect_joined as _detect_joined
    from ..campaigns.sync import read_full_briefs as _read_full

    async def cr_briefs(_: dict) -> dict:
        newly = await _detect_joined(state)  # te uniste en CR: ClipForge lo nota sola
        if newly:
            await notifier.send("Nuevas campañas unidas detectadas: " + ", ".join(newly))
        res = await _read_full(state, ai, notifier.send)
        res["newly_joined"] = newly
        if res["read"]:
            state.queue.enqueue("sources_scan", {}, resource="net", max_attempts=2, priority=120)
        return res

    state.worker.register("cr_briefs", cr_briefs)

    from ..campaigns import autojoin as _autojoin

    async def cr_autojoin(_: dict) -> dict:
        # limo (15-dic): ClipForge se une sola a las campañas que encajan y le avisa si hay algo manual.
        res = await _autojoin.run(state, notifier.send)
        if res["joined"]:
            state.queue.enqueue("cr_briefs", {}, resource="net", max_attempts=2, priority=110)
        return res

    state.worker.register("cr_autojoin", cr_autojoin)

    async def backup_job(_: dict) -> dict:
        with state.sessions() as db:
            key = get_secret(db, state.vault, "app:backup", "key")
        if not key:
            return {"skipped": "sin clave de respaldo"}
        path = create_backup(settings.db_path, settings.data_dir / "backups", key)
        return {"file": path.name}

    state.worker.register("backup", backup_job)

    async def cleanup_job(_: dict) -> dict:
        from ..audit import record as _record
        from ..cleanup import run_cleanup
        rep = await asyncio.to_thread(run_cleanup, state)
        out = rep.to_dict()
        if rep.files:
            with state.sessions.begin() as db:
                _record(db, "worker", "disk.cleanup", **out)
        return out

    state.worker.register("cleanup", cleanup_job)

    async def scheduler() -> None:
        # Respaldo diario: si el último tiene más de 24 h, encola otro.
        # Campañas cada 30 min (si Clipeamos está conectado); tendencias cada 12 h.
        import time as _time
        last_sync = last_trends = last_auto = last_scan = last_full = last_clean = last_join = 0.0
        while True:
            now = _time.time()
            pending_kinds = {j.kind for j in _pending_jobs()}
            if now - last_sync >= 1800 and "campaigns_sync" not in pending_kinds:
                state.queue.enqueue("campaigns_sync", {}, resource="net", max_attempts=3)
                last_sync = now
            if now - last_full >= 3600 and "cr_briefs" not in pending_kinds:
                state.queue.enqueue("cr_briefs", {}, resource="net", max_attempts=2, priority=110)
                last_full = now
            if now - last_scan >= 3600 and "sources_scan" not in pending_kinds:
                state.queue.enqueue("sources_scan", {}, resource="net", max_attempts=2, priority=120)
                last_scan = now
            if now - last_join >= 3 * 3600 and "cr_autojoin" not in pending_kinds:
                state.queue.enqueue("cr_autojoin", {}, resource="net", max_attempts=1, priority=105)
                last_join = now
            if now - last_clean >= 6 * 3600 and "cleanup" not in pending_kinds:
                state.queue.enqueue("cleanup", {}, resource="cpu", max_attempts=1, priority=180)
                last_clean = now
            if now - last_auto >= 600 and "autopilot" not in pending_kinds:
                state.queue.enqueue("autopilot", {}, resource="cpu", max_attempts=1, priority=50)
                last_auto = now
            from datetime import datetime as _dt
            from zoneinfo import ZoneInfo as _Z
            local = _dt.now(_Z("America/Santo_Domingo"))
            if local.weekday() == 0 and local.hour == 9:
                with state.sessions.begin() as db:
                    last_rep = get_secret(db, state.vault, "app:report", "last")
                    if last_rep != local.date().isoformat():
                        put_secret(db, state.vault, "app:report", "last", local.date().isoformat())
                        state.queue.enqueue("report", {}, resource="net", max_attempts=2)
            if now - last_trends >= 43200 and "trends_scan" not in pending_kinds:
                state.queue.enqueue("trends_scan", {}, resource="net", max_attempts=2, priority=150)
                last_trends = now
            backups = sorted((settings.data_dir / "backups").glob("clipforge-*.cfbk"))
            import time as _t
            with state.sessions() as db:
                has_key = bool(get_secret(db, state.vault, "app:backup", "key"))
            if has_key and "backup" not in pending_kinds and (
                    not backups or _t.time() - backups[-1].stat().st_mtime > 86400):
                pending = state.queue.stats().get("queued", 0)
                if pending < 50:
                    state.queue.enqueue("backup", resource="cpu", priority=200)
            await asyncio.sleep(600)

    def _pending_jobs() -> list[Job]:
        with state.sessions() as db:
            return list(db.scalars(select(Job).where(Job.status.in_(["queued", "running"]))))

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        bootstrap_desktop_token(state)
        task = asyncio.create_task(state.worker.run_forever()) if start_worker else None
        sched = asyncio.create_task(scheduler()) if start_worker else None
        yield
        state.worker.stop()
        if sched:
            sched.cancel()
        if task:
            await task

    app = FastAPI(title="ClipForge", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.cf = state
    oauth = OAuthManager(state)
    app.state.oauth = oauth
    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins,
                       allow_methods=["GET", "POST", "DELETE"],
                       allow_headers=["Authorization", "Content-Type"])

    @app.middleware("http")
    async def guard(request: Request, call_next):  # noqa: ANN001
        host = request.headers.get("host", "").rsplit(":", 1)[0].strip("[]")
        if host not in settings.allowed_hosts:
            return JSONResponse({"detail": "Host no permitido"}, status.HTTP_421_MISDIRECTED_REQUEST)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    cr_login_task: dict[str, asyncio.Task] = {}

    @app.post("/api/cr/login")
    async def cr_login(device: AdminDep) -> dict:
        """Abre en esta máquina la ventana del enviador para iniciar sesión (10 min)."""
        running = cr_login_task.get("t")
        if running and not running.done():
            return {"started": False, "detail": "La ventana ya está abierta"}

        async def run() -> None:
            ok = await _cr.login_window(settings.data_dir)
            with state.sessions.begin() as db:
                record(db, device.name, "cr.login", ok=ok)
        cr_login_task["t"] = asyncio.create_task(run())
        return {"started": True}

    @app.get("/api/cr/status")
    async def cr_status(_: AdminDep) -> dict:
        task = cr_login_task.get("t")
        return {"login_window_open": bool(task and not task.done()),
                "profile": _cr.profile_dir(settings.data_dir).exists(),
                "steps_custom": _cr.steps_path(settings.data_dir).exists()}

    @app.post("/api/cr/sync-joined", status_code=202)
    def cr_sync_joined(device: AdminDep) -> dict:
        """Busca en segundo plano las campañas a las que te uniste en CR y lee su material."""
        job = state.queue.enqueue("cr_briefs", {}, resource="net", max_attempts=2, priority=60)
        with state.sessions.begin() as db:
            record(db, device.name, "cr.joined_sync_requested", job_id=job)
        return {"job_id": job}

    @app.post("/api/cr/consent")
    def cr_consent(body: CRConsentIn, device: AdminDep) -> dict:
        _cr.set_consent(state, body.accept_requirements, device.name)
        with state.sessions.begin() as db:
            record(db, device.name, "cr.consent", accept=body.accept_requirements)
        return {"accept_requirements": _cr.consent_given(state)}

    @app.post("/api/cr/explore")
    async def cr_explore(body: CRExploreIn, _: AdminDep) -> dict:
        try:
            return await _cr.explore(settings.data_dir, body.url, body.click_text)
        except _cr.CRError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    @app.get("/api/overview")
    def overview(st: StateDep, device: ViewerDep) -> dict:
        from sqlalchemy import func as _f
        with st.sessions() as db:
            accounts = db.scalars(select(Account.id).where(Account.status != "removed")).all()
            pubs = {k: v for k, v in db.execute(
                select(Publication.status, _f.count()).group_by(Publication.status)).all()}
            clips = {k: v for k, v in db.execute(
                select(Clip.status, _f.count()).group_by(Clip.status)).all()}
            sources = {k: v for k, v in db.execute(
                select(SourceVideo.status, _f.count()).group_by(SourceVideo.status)).all()}
            setup = {
                "youtube_app": oauth.configured("youtube"),
                "instagram_app": oauth.configured("instagram"),
                "telegram": bool(get_secret(db, st.vault, "app:telegram", "chat_id")),
                "backup_key": bool(get_secret(db, st.vault, "app:backup", "key")),
            }
        return {
            "version": __version__,
            "dry_run": st.settings.dry_run,
            "paused": st.worker.paused,
            "free_disk_gb": round(st.worker.free_disk_gb(), 1),
            "jobs": st.queue.stats(),
            "accounts": len(accounts),
            "key_protection": "dpapi" if is_production_grade() else "dev-file",
            "you": {"device": device.name, "scope": device.scope},
            "publications": pubs,
            "clips": clips,
            "sources": sources,
            "setup": setup if device.scope == "admin" else None,
        }

    @app.get("/api/accounts/board")
    def accounts_board_route(st: StateDep, _: ViewerDep) -> dict:
        from ..autopilot import accounts_board
        return accounts_board(st)

    @app.get("/api/campaigns/autojoin")
    def autojoin_preview(st: StateDep, _: ViewerDep) -> list[dict]:
        from ..campaigns.autojoin import candidates
        return candidates(st)[:40]

    @app.get("/api/activity/now")
    def activity_now(st: StateDep, _: ViewerDep) -> dict:
        from ..activity import now_doing
        return now_doing(st)

    @app.get("/api/accounts")
    def list_accounts(st: StateDep, _: ViewerDep) -> list[dict]:
        with st.sessions() as db:
            return [
                {"id": a.id, "platform": a.platform, "handle": a.handle, "language": a.language,
                 "status": a.status, "daily_cap": a.daily_cap, "topic": a.topic, "paused": bool(a.paused)}
                for a in db.scalars(select(Account).where(Account.status != "removed").order_by(Account.id))
            ]

    @app.get("/api/publications")
    def list_publications(st: StateDep, _: ViewerDep, limit: int = 40) -> list[dict]:
        limit = max(1, min(limit, 200))
        with st.sessions() as db:
            rows = db.execute(select(Publication, Account).join(Account, Publication.account_id == Account.id)
                              .order_by(Publication.id.desc()).limit(limit)).all()
            return [{"id": p.id, "title": p.title, "format": p.format, "status": p.status,
                     "url": p.url, "dry_run": p.dry_run, "platform": a.platform, "account": a.handle,
                     "created_at": _iso(p.created_at)} for p, a in rows]

    @app.get("/api/jobs")
    def list_jobs(st: StateDep, _: ViewerDep, limit: int = 50) -> list[dict]:
        limit = max(1, min(limit, 200))
        with st.sessions() as db:
            rows = list(db.scalars(select(Job).order_by(Job.id.desc()).limit(limit)).all())
            # Los fallos sin resolver van arriba aunque sean antiguos, para verlos sin buscar.
            seen = {j.id for j in rows}
            failures = [j for j in st.queue.open_failures() if j.id not in seen]
            rows = failures + sorted(rows, key=lambda j: (j.status != "dead", -j.id))
            return [{"id": j.id, "kind": j.kind, "resource": j.resource, "status": j.status,
                     "attempts": j.attempts, "last_error": j.last_error, "result": j.result,
                     "created_at": _iso(j.created_at)} for j in rows]


    @app.post("/api/publications", status_code=201)
    def create_publication(body: PublishIn, st: StateDep, device: AdminDep) -> dict:
        try:
            path = resolve_media_path(st, body.video)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not path.is_file():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No existe ese video en la carpeta media")
        with st.sessions.begin() as db:
            account = db.get(Account, body.account_id)
            if account is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Cuenta inexistente")
            if reason := account_block(load_control(st), account):
                raise HTTPException(status.HTTP_409_CONFLICT, f"Esta cuenta no puede publicar ahora: {reason}")
            if body.format == "reel" and account.platform != "instagram":
                raise HTTPException(422, "Reel solo es para Instagram")
            if body.format in {"short", "normal"} and account.platform != "youtube":
                raise HTTPException(422, "Short o normal es para YouTube")
            pub = Publication(account_id=account.id, title=body.title, description=body.description,
                              video_path=str(path), format=body.format, dry_run=st.settings.dry_run)
            db.add(pub)
            db.flush()
            record(db, device.name, "publish.requested", publication_id=pub.id,
                   account=account.handle, format=body.format, dry_run=pub.dry_run)
            pub_id = pub.id
        job_id = st.queue.enqueue("publish", {"publication_id": pub_id}, resource="net")
        return {"publication_id": pub_id, "job_id": job_id, "dry_run": st.settings.dry_run}

    @app.post("/api/control/{action}")
    def control(action: Literal["pause", "resume"], st: StateDep, device: AdminDep) -> dict:
        st.worker.paused = action == "pause"
        save_control(st, paused=st.worker.paused)
        with st.sessions.begin() as db:
            record(db, device.name, f"engine.{action}")
        return {"paused": st.worker.paused}


    @app.post("/api/devices", status_code=201)
    def add_viewer_device(body: DeviceIn, st: StateDep, device: AdminDep) -> dict:
        """Crea un acceso de solo lectura (para el móvil). El token se muestra una sola vez."""
        token = new_token()
        with st.sessions.begin() as db:
            new = Device(name=body.name, token_hash=hash_token(token), scope="viewer")
            db.add(new)
            db.flush()
            record(db, device.name, "device.added", device_id=new.id, name=body.name)
            return {"id": new.id, "name": new.name, "scope": "viewer", "token": token}

    @app.get("/api/devices")
    def list_devices(st: StateDep, _: AdminDep) -> list[dict]:
        with st.sessions() as db:
            return [{"id": d.id, "name": d.name, "scope": d.scope, "revoked": d.revoked,
                     "last_seen_at": _iso(d.last_seen_at)}
                    for d in db.scalars(select(Device).order_by(Device.id))]

    @app.delete("/api/devices/{device_id}")
    def revoke_device(device_id: int, st: StateDep, device: AdminDep) -> dict:
        with st.sessions.begin() as db:
            target = db.get(Device, device_id)
            if target is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Dispositivo inexistente")
            if target.scope == "admin":
                raise HTTPException(status.HTTP_409_CONFLICT, "El escritorio no se puede revocar")
            target.revoked = True
            record(db, device.name, "device.revoked", device_id=device_id)
        return {"revoked": True}

    @app.get("/api/audit")
    def audit(st: StateDep, _: AdminDep, limit: int = 100) -> dict:
        limit = max(1, min(limit, 500))
        with st.sessions() as db:
            ok, broken = verify_chain(db)
            rows = db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)).all()
            return {"intact": ok, "first_broken_id": broken,
                    "events": [{"id": e.id, "at": _iso(e.at), "actor": e.actor, "action": e.action,
                                "detail": e.detail} for e in rows]}

    @app.post("/api/backup/setup")
    def backup_setup(st: StateDep, device: AdminDep) -> dict:
        """Crea la clave de respaldo y la muestra UNA vez, para guardarla en Bóveda."""
        with st.sessions.begin() as db:
            if get_secret(db, st.vault, "app:backup", "key"):
                raise HTTPException(status.HTTP_409_CONFLICT, "La clave de respaldo ya existe")
            key = new_backup_key()
            put_secret(db, st.vault, "app:backup", "key", key)
            record(db, device.name, "backup.key_created")
        st.queue.enqueue("backup", resource="cpu", priority=200)
        return {"backup_key": key}

    @app.post("/api/notify/telegram")
    async def telegram_setup(body: TelegramIn, device: AdminDep) -> dict:
        try:
            notifier.configure(body.bot_token.strip(), body.chat_id.strip())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        ok = await notifier.send("ClipForge conectado. Aquí te llegarán los avisos.")
        with state.sessions.begin() as db:
            record(db, device.name, "notify.telegram_set", test_sent=ok)
        return {"test_sent": ok}

    @app.get("/api/providers")
    def providers(_: AdminDep) -> dict:
        return {name: {"configured": oauth.configured(name)} for name in PROVIDERS}

    @app.post("/api/providers/{provider}/client")
    def set_client(provider: str, body: ClientIn, _: AdminDep) -> dict:
        try:
            oauth.set_client(provider, body.client_id.strip(), body.client_secret.strip(), body.config_id.strip())
        except OAuthError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
        return {"configured": True}

    @app.post("/api/oauth/{provider}/start")
    def oauth_start(provider: str, _: AdminDep) -> dict:
        redirect = f"http://127.0.0.1:{settings.port}/oauth/callback/{provider}"
        if provider == "instagram":
            # Meta solo acepta URIs https: pasa por el rebote https local (https_bounce.py).
            redirect = f"https://localhost:{settings.https_bounce_port}/oauth/callback/{provider}"
        try:
            return {"url": oauth.start(provider, redirect)}
        except OAuthError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc

    @app.get("/oauth/callback/{provider}", response_class=HTMLResponse)
    async def oauth_callback(provider: str, state: str = "", code: str = "", error: str = "") -> HTMLResponse:
        # Sin token de dispositivo: lo protege el parámetro state de un solo uso.
        if error or not code or not state:
            return _page("No se conectó la cuenta", "Se canceló el inicio de sesión.", 400)
        if provider == "clipeamos":
            try:
                await mcp.finish(state, code)
            except McpError as exc:
                return _page("No se conectó Clipeamos", str(exc), 400)
            app.state.cf.queue.enqueue("campaigns_sync", {}, resource="net", max_attempts=3)
            return _page("Clipeamos conectado", "Listo. Ya puedes cerrar esta pestaña.")
        try:
            ids = await oauth.finish(provider, state, code)
        except OAuthError as exc:
            return _page("No se conectó la cuenta", str(exc), 400)
        return _page("Cuenta conectada", f"Listo: {len(ids)} cuenta(s) conectada(s). Ya puedes cerrar esta pestaña.")

    register_clip_routes(app, state)
    register_campaign_routes(app, state, ai, mcp, notifier.send)
    register_autopilot_routes(app, state)
    register_control_routes(app)
    register_storage_routes(app, state)

    dash = settings.dashboard_dir
    if dash and (dash / "index.html").is_file():
        root = dash.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        def dashboard(path: str) -> FileResponse:
            # Archivos del dashboard; cualquier otra ruta devuelve la SPA.
            if path.startswith(("api/", "oauth/", "media/")):
                raise HTTPException(status.HTTP_404_NOT_FOUND)
            target = (root / path).resolve()
            if path and target.is_relative_to(root) and target.is_file():
                return FileResponse(target)
            return FileResponse(root / "index.html")

    return app


def _page(title: str, message: str, code: int = 200) -> HTMLResponse:
    from html import escape
    body = (f"<!doctype html><html lang='es'><meta charset='utf-8'><title>{escape(title)}</title>"
            "<body style='font-family:system-ui;background:#0B0B12;color:#eee;display:grid;place-items:center;height:100vh'>"
            f"<div><h1>{escape(title)}</h1><p>{escape(message)}</p></div></body></html>")
    resp = HTMLResponse(body, status_code=code)
    resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
    return resp


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None
