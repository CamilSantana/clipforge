"""Publicación de Reels con la API de Instagram (inicio de sesión con Facebook).

Flujo oficial: crear contenedor REELS con video_url → esperar status_code FINISHED →
media_publish. Opcional: Trial Reels (solo se muestran a no seguidores y se gradúan
si funcionan) con trial_params.graduation_strategy = SS_PERFORMANCE.
"""

from __future__ import annotations

import asyncio

import httpx

from ..oauth import GRAPH_VERSION

GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"


class InstagramError(RuntimeError):
    pass


class InstagramAuthError(InstagramError):
    pass


def _check(r: httpx.Response) -> dict:
    data = r.json() if r.content else {}
    if r.status_code >= 400 or "error" in data:
        err = data.get("error", {})
        if r.status_code == 401 or err.get("code") == 190:
            raise InstagramAuthError("La cuenta de Instagram necesita reconectarse")
        raise InstagramError(str(err.get("message", f"HTTP {r.status_code}"))[:300])
    return data


async def publish_reel(http: httpx.AsyncClient, ig_user_id: str, token: str, video_url: str, caption: str,
                       *, cover_url: str | None = None, trial: bool = False, share_to_feed: bool = True,
                       poll_seconds: float = 10, max_polls: int = 60) -> dict:
    params = {"media_type": "REELS", "video_url": video_url, "caption": caption[:2200],
              "share_to_feed": "true" if share_to_feed and not trial else "false", "access_token": token}
    if cover_url:
        params["cover_url"] = cover_url
    if trial:
        params["trial_params"] = '{"graduation_strategy":"SS_PERFORMANCE"}'
    container = _check(await http.post(f"{GRAPH}/{ig_user_id}/media", data=params))["id"]
    for _ in range(max_polls):
        st = _check(await http.get(f"{GRAPH}/{container}", params={"fields": "status_code,status",
                                                                     "access_token": token}))
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise InstagramError(f"Instagram no procesó el video: {st.get('status', code)}"[:300])
        await asyncio.sleep(poll_seconds)
    else:
        raise InstagramError("Instagram tardó demasiado en procesar el video")
    media = _check(await http.post(f"{GRAPH}/{ig_user_id}/media_publish",
                                   data={"creation_id": container, "access_token": token}))["id"]
    info = _check(await http.get(f"{GRAPH}/{media}", params={"fields": "permalink", "access_token": token}))
    return {"id": media, "url": info.get("permalink")}
