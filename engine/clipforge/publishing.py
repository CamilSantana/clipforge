"""Publicación en YouTube e Instagram. En modo ensayo se simula todo y queda registrado."""

from __future__ import annotations

import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from .audit import record
from .control import SOURCES, account_block, load_control, release_conflicts, source_allowed
from .jobs.worker import PermanentError
from .media_probe import ProbeError, check_for_format, probe
from .publishers import youtube
from .state import AppState
from .storage.models import Account, Campaign, Clip, Publication, SourceVideo
from .storage.secrets_repo import get_secret

log = logging.getLogger("clipforge.publishing")
VIDEO_EXT = {".mp4", ".mov"}
# Una subida automática que se quedó atrás (PC apagado, motor en pausa) se suelta y se vuelve a
# programar: si no, al encender el PC saldrían todas de golpe y fuera de hora.
LATE_LIMIT = timedelta(hours=2)

# Categoría de YouTube según el tema del canal o de la campaña (ids oficiales de videoCategories).
YOUTUBE_CATEGORY = {"gaming": "20", "streamers": "24", "music": "10", "sports": "17", "film": "1",
                    "business": "22", "tech": "28", "anime": "1", "general": "24"}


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


def make_publish_dead_hook(state: AppState):
    """Si el trabajo de subir muere, la publicación no puede quedarse "pendiente" para siempre."""
    def on_dead(payload: dict[str, Any], error: str) -> None:
        with state.sessions.begin() as db:
            pub = db.get(Publication, payload.get("publication_id"))
            if pub is not None and pub.status == "pending":
                pub.status = "failed"
                record(db, "worker", "publish.failed", publication_id=pub.id, error=error[:200])
    return on_dead


def make_publish_handler(state: AppState, http: httpx.AsyncClient | None = None, notify=None):
    client = http or httpx.AsyncClient(timeout=httpx.Timeout(60, read=300))

    async def handle(payload: dict[str, Any]) -> dict[str, Any]:
        with state.sessions() as db:
            pub = db.get(Publication, payload["publication_id"])
            account = db.get(Account, pub.account_id) if pub else None
            camp = db.get(Campaign, pub.campaign_id) if pub and pub.campaign_id else None
        if pub is None or account is None:
            raise PermanentError("Publicación o cuenta inexistente")
        if pub.status != "pending":
            return {"skipped": f"publicación en estado {pub.status}"}  # cancelada o ya hecha
        # Última palabra del centro de control, por si cambió después de programarla.
        control = load_control(state)
        reason = account_block(control, account)
        if reason is None and camp is not None and not source_allowed(control, account, camp.source):
            reason = f"La cuenta ya no trabaja para {SOURCES.get(camp.source, camp.source)}"
        due = pub.scheduled_at if pub.scheduled_at is None or pub.scheduled_at.tzinfo else (
            pub.scheduled_at.replace(tzinfo=UTC))
        if reason is None and pub.auto and pub.upload_started_at is None and due is not None \
                and datetime.now(UTC) - due > LATE_LIMIT:
            reason = "Se pasó su hora; el autopiloto la vuelve a programar"
        if reason is not None:
            _finish(pub.id, "released", actor_detail={"reason": reason})
            return {"released": reason}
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
            out = await _publish_youtube(pub, account, camp)
        elif account.platform == "instagram":
            out = await _publish_instagram(pub, account)
        else:
            raise PermanentError(f"Plataforma no soportada: {account.platform}")
        if camp is not None and camp.source == "clipeamos" and out.get("url"):
            await _tell(f"Clip publicado para Clipeamos ({camp.name}). Entrega este enlace: {out['url']}")
        return out

    async def _tell(text: str) -> None:
        if notify is None:
            return
        try:
            await notify(text)
        except httpx.HTTPError:  # un aviso fallido no puede repetir una subida ya hecha
            log.warning("No se pudo enviar el aviso")

    async def _needs_reauth(pub: Publication, account: Account, exc: Exception) -> dict[str, Any]:
        """El permiso caducó: se para solo esta cuenta, se sueltan sus subidas y se avisa una vez."""
        with state.sessions.begin() as db:
            acc = db.get(Account, account.id)
            first = acc.status == "active"
            acc.status = "needs_reauth"
            record(db, "worker", "account.needs_reauth", account=account.handle)
            db.flush()
            released = release_conflicts(db, load_control(state), "worker", [account.id])
        if first:
            await _tell(f"{account.handle}: {exc}. ClipForge soltó sus {len(released)} subida(s) programada(s). "
                        "Vuelve a conectarla en Cuentas.")
        return {"needs_reauth": account.handle, "released": len(released)}

    def _mark_started(pub: Publication) -> None:
        with state.sessions.begin() as db:
            db.get(Publication, pub.id).upload_started_at = datetime.now(UTC)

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
        if pub.upload_started_at is not None:
            try:
                found = await instagram.find_recent(client, account.external_id, token, _ig_caption(pub),
                                                    pub.upload_started_at)
            except instagram.InstagramAuthError as exc:
                return await _needs_reauth(pub, account, exc)
            if found:
                _finish(pub.id, "published", external_id=found["id"], url=found.get("url"),
                        published_at=pub.upload_started_at, actor_detail={"platform": "instagram", "account": account.handle, "recovered": True})
                return found
        r2 = R2(cfg, client)
        key = f"tmp/{pub.id}-{secrets.token_hex(8)}.mp4"
        await r2.put_file(Path(pub.video_path), key)
        try:
            caption = _ig_caption(pub)
            _mark_started(pub)
            out = await instagram.publish_reel(client, account.external_id, token, r2.get_url(key), caption,
                                               trial=bool(getattr(pub, "trial", False)))
        except instagram.InstagramAuthError as exc:
            return await _needs_reauth(pub, account, exc)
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

    async def _publish_youtube(pub: Publication, account: Account, camp: Campaign | None) -> dict[str, Any]:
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
            return await _needs_reauth(pub, account, exc)
        if pub.upload_started_at is not None:
            # Un intento anterior llegó a empezar. Se mira el canal antes de repetir, para no duplicar.
            vid = await youtube.find_recent(client, token, pub.title, pub.upload_started_at)
            if vid:
                return _published_youtube(pub, account, vid, recovered=True)
        _mark_started(pub)
        topic = (camp.topic if camp else None) or account.topic
        video = await youtube.upload(client, token, youtube.UploadRequest(
            path=Path(pub.video_path), title=pub.title, description=pub.description,
            language=(account.language or None), audio_language=audio_lang,
            category_id=YOUTUBE_CATEGORY.get(topic or "", "24")))
        return _published_youtube(pub, account, video["id"])

    def _published_youtube(pub: Publication, account: Account, vid: str, recovered: bool = False) -> dict[str, Any]:
        url = f"https://www.youtube.com/shorts/{vid}" if pub.format == "short" else f"https://youtu.be/{vid}"
        _finish(pub.id, "published", external_id=vid, url=url,
                published_at=pub.upload_started_at if recovered else None,
                actor_detail={"platform": "youtube", "account": account.handle, "recovered": recovered})
        return {"video_id": vid, "url": url}

    def _finish(pub_id: int, status: str, *, external_id: str | None = None, url: str | None = None,
                published_at: datetime | None = None, actor_detail: dict[str, Any]) -> None:
        with state.sessions.begin() as db:
            pub = db.get(Publication, pub_id)
            pub.status = status
            if external_id:
                pub.external_id, pub.url = external_id, url
            if status in {"published", "simulated"}:
                pub.published_at = published_at or datetime.now(UTC)
            camp = db.get(Campaign, pub.campaign_id) if pub.campaign_id else None
            source = camp.source if camp is not None and status in {"published", "simulated"} else None
            if source == "clipeamos":
                # Su conexión oficial es de solo lectura: el enlace lo entrega limo (bandeja "Por entregar").
                pub.cr_status = "por_enviar" if status == "published" else "ensayo"
            if status in {"published", "simulated"} and pub.clip_id:
                clip = db.get(Clip, pub.clip_id)
                if clip is not None:
                    clip.status = "published"
            record(db, "worker", f"publish.{status}", publication_id=pub_id, **actor_detail)
        if status == "published":
            from .learning import schedule_metrics
            schedule_metrics(state, pub_id)
        if source == "contentrewards":
            # Content Rewards exige enviar el post en 30 min: va con prioridad alta.
            state.queue.enqueue("cr_submit", {"publication_id": pub_id}, resource="net", priority=10,
                                max_attempts=3, delay=timedelta(minutes=1))
        if status in {"published", "simulated"}:
            # Capa 5 del inspector: comprobar el video ya subido cuando la plataforma lo procese.
            state.queue.enqueue("verify_upload", {"publication_id": pub_id}, resource="net",
                                delay=timedelta(minutes=0 if status == "simulated" else 10), max_attempts=4)

    return handle


def _ig_caption(pub: Publication) -> str:
    return "\n\n".join(x for x in (pub.title, pub.description) if x)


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
