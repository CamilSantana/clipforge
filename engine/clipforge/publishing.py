"""Publicación manual (fase 1). En modo ensayo se simula todo y queda registrado."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from .audit import record
from .jobs.worker import PermanentError
from .media_probe import ProbeError, check_for_format, probe
from .publishers import youtube
from .state import AppState
from .storage.models import Account, Clip, Publication, SourceVideo
from .storage.secrets_repo import get_secret

VIDEO_EXT = {".mp4", ".mov"}


def r2_config(state: AppState):
    from .publishers.r2 import R2Config
    with state.sessions() as db:
        raw = get_secret(db, state.vault, "app:r2", "config")
    if not raw:
        return None
    return R2Config(**json.loads(raw))


def resolve_media_path(state: AppState, relative: str) -> Path:
    """Solo se publican archivos dentro de la carpeta media del motor (evita rutas tramposas)."""
    root = (state.settings.data_dir / "media").resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("La ruta del video debe estar dentro de la carpeta media")
    if path.suffix.lower() not in VIDEO_EXT:
        raise ValueError("Solo se aceptan videos .mp4 o .mov")
    return path


def make_publish_handler(state: AppState, http: httpx.AsyncClient | None = None):
    client = http or httpx.AsyncClient(timeout=httpx.Timeout(60, read=300))

    async def handle(payload: dict[str, Any]) -> dict[str, Any]:
        with state.sessions() as db:
            pub = db.get(Publication, payload["publication_id"])
            account = db.get(Account, pub.account_id) if pub else None
        if pub is None or account is None:
            raise PermanentError("Publicación o cuenta inexistente")
        if pub.status != "pending":
            return {"skipped": f"publicación en estado {pub.status}"}  # cancelada o ya hecha
        if account.status != "active":
            raise PermanentError("La cuenta no está activa")
        path = Path(pub.video_path)
        if not path.is_file():
            raise PermanentError("El archivo de video ya no existe")

        try:
            problems = check_for_format(probe(path), pub.format)
        except ProbeError as exc:
            if not pub.dry_run:
                raise PermanentError(str(exc)) from exc
            problems = []  # en ensayo se permite probar sin FFmpeg instalado
        if problems:
            _finish(pub.id, "failed", actor_detail={"problems": problems})
            raise PermanentError("; ".join(problems))

        if pub.dry_run:
            _finish(pub.id, "simulated", actor_detail={"platform": account.platform, "account": account.handle})
            return {"simulated": True}

        if account.platform == "youtube":
            return await _publish_youtube(pub, account)
        if account.platform == "instagram":
            return await _publish_instagram(pub, account)
        raise PermanentError(f"Plataforma no soportada: {account.platform}")

    async def _publish_instagram(pub: Publication, account: Account) -> dict[str, Any]:
        from .publishers import instagram
        from .publishers.r2 import R2
        cfg = r2_config(state)
        if cfg is None:
            raise PermanentError("Instagram necesita el hosting temporal en Cloudflare R2 (Ajustes)")
        with state.sessions() as db:
            token = (get_secret(db, state.vault, f"account:{account.id}", "access_token")
                     or get_secret(db, state.vault, f"account:{account.id}", "page_token"))
        if not token:
            raise PermanentError("La cuenta de Instagram no está conectada")
        r2 = R2(cfg, client)
        key = f"tmp/{pub.id}-{secrets.token_hex(8)}.mp4"
        await r2.put_file(Path(pub.video_path), key)
        try:
            caption = "\n\n".join(x for x in (pub.title, pub.description) if x)
            out = await instagram.publish_reel(client, account.external_id, token, r2.get_url(key), caption,
                                               trial=bool(getattr(pub, "trial", False)))
        except instagram.InstagramAuthError as exc:
            with state.sessions.begin() as db:
                db.get(Account, account.id).status = "needs_reauth"
                record(db, "worker", "account.needs_reauth", account=account.handle)
            raise PermanentError(str(exc)) from exc
        except instagram.InstagramError as exc:
            raise PermanentError(str(exc)) from exc
        finally:
            try:
                await r2.delete(key)
            except httpx.HTTPError:
                pass
        _finish(pub.id, "published", external_id=out["id"], url=out.get("url"),
                actor_detail={"platform": "instagram", "account": account.handle})
        return out

    async def _publish_youtube(pub: Publication, account: Account) -> dict[str, Any]:
        with state.sessions() as db:
            cid = get_secret(db, state.vault, "app:youtube", "client_id")
            sec = get_secret(db, state.vault, "app:youtube", "client_secret")
            refresh = get_secret(db, state.vault, f"account:{account.id}", "refresh_token")
            clip = db.get(Clip, pub.clip_id) if pub.clip_id else None
            src = db.get(SourceVideo, clip.source_id) if clip else None
            audio_lang = (src.language or None) if src else None
        if not (cid and sec and refresh):
            raise PermanentError("La cuenta de YouTube no está conectada")
        try:
            token = await youtube.access_token(client, cid, sec, refresh)
        except youtube.YouTubeAuthError as exc:
            with state.sessions.begin() as db:
                db.get(Account, account.id).status = "needs_reauth"
                record(db, "worker", "account.needs_reauth", account=account.handle)
            raise PermanentError(str(exc)) from exc
        video = await youtube.upload(client, token, youtube.UploadRequest(
            path=Path(pub.video_path), title=pub.title, description=pub.description,
            language=(account.language or None), audio_language=audio_lang))
        vid = video["id"]
        url = f"https://www.youtube.com/shorts/{vid}" if pub.format == "short" else f"https://youtu.be/{vid}"
        _finish(pub.id, "published", external_id=vid, url=url,
                actor_detail={"platform": "youtube", "account": account.handle})
        return {"video_id": vid, "url": url}

    def _finish(pub_id: int, status: str, *, external_id: str | None = None, url: str | None = None,
                actor_detail: dict[str, Any]) -> None:
        with state.sessions.begin() as db:
            pub = db.get(Publication, pub_id)
            pub.status = status
            if external_id:
                pub.external_id, pub.url = external_id, url
            if status in {"published", "simulated"}:
                pub.published_at = datetime.now(UTC)
            needs_cr = status in {"published", "simulated"} and pub.campaign_id is not None
            if status in {"published", "simulated"} and pub.clip_id:
                clip = db.get(Clip, pub.clip_id)
                if clip is not None:
                    clip.status = "published"
            record(db, "worker", f"publish.{status}", publication_id=pub_id, **actor_detail)
        if status == "published":
            from .learning import schedule_metrics
            schedule_metrics(state, pub_id)
        if needs_cr:
            # Content Rewards exige enviar el post en 30 min: va con prioridad alta.
            state.queue.enqueue("cr_submit", {"publication_id": pub_id}, resource="net", priority=10,
                                max_attempts=3, delay=timedelta(minutes=1))
        if status in {"published", "simulated"}:
            # Capa 5 del inspector: comprobar el video ya subido cuando la plataforma lo procese.
            state.queue.enqueue("verify_upload", {"publication_id": pub_id}, resource="net",
                                delay=timedelta(minutes=0 if status == "simulated" else 10), max_attempts=4)

    return handle


def make_verify_handler(state: AppState, http: httpx.AsyncClient | None = None):
    """Capa 5: después de subir, confirma que la plataforma procesó el video sin rechazarlo."""
    client = http or httpx.AsyncClient(timeout=30)

    def _mark(pub: Publication, verdict: str, detail: dict[str, Any]) -> None:
        with state.sessions.begin() as db:
            p = db.get(Publication, pub.id)
            p.verified = verdict
            if verdict == "fallo":
                p.status = "failed"
            if p.clip_id:
                clip = db.get(Clip, p.clip_id)
                if clip is not None:
                    insp = dict(clip.inspection or {})
                    layers = dict(insp.get("layers", {}))
                    layers["tras_subir"] = {"ok": "ok", "ensayo": "ensayo", "fallo": "fallo"}[verdict]
                    insp["layers"] = layers
                    insp["upload"] = detail
                    clip.inspection = insp
            record(db, "worker", "publish.verified", publication_id=pub.id, verdict=verdict, **detail)

    async def handle(payload: dict[str, Any]) -> dict[str, Any]:
        with state.sessions() as db:
            pub = db.get(Publication, payload["publication_id"])
            account = db.get(Account, pub.account_id) if pub else None
        if pub is None or account is None:
            raise PermanentError("Publicación inexistente")
        if pub.dry_run or pub.status == "simulated":
            _mark(pub, "ensayo", {})
            return {"verified": "ensayo"}
        if account.platform != "youtube" or not pub.external_id:
            return {"skipped": "solo YouTube por ahora"}
        with state.sessions() as db:
            cid = get_secret(db, state.vault, "app:youtube", "client_id")
            sec = get_secret(db, state.vault, "app:youtube", "client_secret")
            refresh = get_secret(db, state.vault, f"account:{account.id}", "refresh_token")
        token = await youtube.access_token(client, cid, sec, refresh)
        info = await youtube.video_status(client, token, pub.external_id)
        if not info.get("found") or info.get("upload_status") in {"rejected", "failed", "deleted"}:
            _mark(pub, "fallo", {"reason": info.get("rejection") or info.get("failure") or "no encontrado"})
            return {"verified": "fallo"}
        if info.get("upload_status") == "uploaded" or info.get("processing") == "processing":
            raise RuntimeError("YouTube aún está procesando el video")  # se reintenta más tarde
        _mark(pub, "ok", {"privacy": info.get("privacy")})
        return {"verified": "ok"}

    return handle
