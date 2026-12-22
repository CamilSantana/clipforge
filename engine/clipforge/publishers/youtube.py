"""Subida a YouTube con el protocolo reanudable (aguanta cortes de internet)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
API_URL = "https://www.googleapis.com/youtube/v3"
CHUNK = 8 * 1024 * 1024  # múltiplo de 256 KB, como pide Google


class YouTubeAuthError(RuntimeError):
    """El refresh token ya no sirve: hay que reconectar la cuenta."""


class YouTubeError(RuntimeError):
    pass


@dataclass
class UploadRequest:
    path: Path
    title: str
    description: str
    synthetic_media: bool = False
    category_id: str = "24"  # Entretenimiento
    privacy: str = "public"
    language: str | None = None  # "en"/"es": idioma del título/descripción (público al que se muestra)
    audio_language: str | None = None  # idioma real del audio del clip


async def access_token(http: httpx.AsyncClient, client_id: str, client_secret: str, refresh: str) -> str:
    resp = await http.post(TOKEN_URL, data={"client_id": client_id, "client_secret": client_secret,
                                            "refresh_token": refresh, "grant_type": "refresh_token"})
    if resp.status_code in (400, 401):
        raise YouTubeAuthError("La cuenta de YouTube necesita reconectarse")
    resp.raise_for_status()
    return resp.json()["access_token"]


async def upload(http: httpx.AsyncClient, token: str, req: UploadRequest) -> dict:
    size = req.path.stat().st_size
    meta = {
        "snippet": {"title": req.title[:100], "description": req.description[:5000],
                    "categoryId": req.category_id,
                    **({"defaultLanguage": req.language} if req.language else {}),
                    **({"defaultAudioLanguage": req.audio_language} if req.audio_language else {})},
        "status": {"privacyStatus": req.privacy, "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": req.synthetic_media},
    }
    headers = {"Authorization": f"Bearer {token}", "X-Upload-Content-Type": "video/*",
               "X-Upload-Content-Length": str(size)}
    init = await http.post(UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
                           json=meta, headers=headers)
    if init.status_code != 200 or "location" not in init.headers:
        raise YouTubeError(f"YouTube no aceptó iniciar la subida ({init.status_code})")
    session_url = init.headers["location"]

    offset = 0
    with req.path.open("rb") as fh:
        while offset < size:
            fh.seek(offset)
            chunk = fh.read(CHUNK)
            end = offset + len(chunk) - 1
            resp = await http.put(session_url, content=chunk, headers={
                "Authorization": f"Bearer {token}",
                "Content-Range": f"bytes {offset}-{end}/{size}"})
            if resp.status_code in (200, 201):
                return resp.json()
            if resp.status_code == 308:
                rng = resp.headers.get("range")
                offset = int(rng.rsplit("-", 1)[1]) + 1 if rng else 0
                continue
            raise YouTubeError(f"La subida se cortó ({resp.status_code})")
    raise YouTubeError("YouTube no confirmó la subida")


async def find_recent(http: httpx.AsyncClient, token: str, title: str, since: datetime) -> str | None:
    """Id del video con ese título subido al canal desde `since` (para no repetir una subida cortada).
    Si no se puede comprobar, lanza: es preferible reintentar luego que publicar dos veces."""
    headers = {"Authorization": f"Bearer {token}"}
    r = await http.get(f"{API_URL}/channels", params={"part": "contentDetails", "mine": "true"}, headers=headers)
    r.raise_for_status()
    items = r.json().get("items", [])
    if not items:
        return None
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    r = await http.get(f"{API_URL}/playlistItems", headers=headers,
                       params={"part": "snippet", "playlistId": uploads, "maxResults": 20})
    if r.status_code == 404:  # canal sin ningún video todavía
        return None
    r.raise_for_status()
    start = (since if since.tzinfo else since.replace(tzinfo=UTC)) - timedelta(minutes=5)
    for it in r.json().get("items", []):
        snip = it["snippet"]
        when = datetime.fromisoformat(snip["publishedAt"].replace("Z", "+00:00"))
        if when >= start and " ".join(snip["title"].split()) == " ".join(title[:100].split()):
            return snip["resourceId"]["videoId"]
    return None


async def video_status(http: httpx.AsyncClient, token: str, video_id: str) -> dict:
    """Estado del video tras subirlo (capa 5 del inspector)."""
    r = await http.get("https://www.googleapis.com/youtube/v3/videos",
                       params={"part": "status,processingDetails,contentDetails", "id": video_id},
                       headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    items = r.json().get("items", [])
    if not items:
        return {"found": False}
    it = items[0]
    st, pd = it.get("status", {}), it.get("processingDetails", {})
    return {"found": True, "upload_status": st.get("uploadStatus"), "rejection": st.get("rejectionReason"),
            "failure": st.get("failureReason"), "privacy": st.get("privacyStatus"),
            "processing": pd.get("processingStatus"), "duration": it.get("contentDetails", {}).get("duration")}
