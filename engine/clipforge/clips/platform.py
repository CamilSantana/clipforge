"""Videos y directos de plataformas, SOLO cuando el brief de la campaña los autoriza.

limo decidió (2026-12-11) que ClipForge baje de YouTube, Twitch o Kick únicamente los
canales/videos que nombre el brief de una campaña, y solo dentro del rango de fechas
que pida. Todo lo demás sigue bloqueado en sources.normalize_url.

- Un enlace vale si es un video listado en el brief o si su canal está en el brief.
  La comprobación se hace con los metadatos reales del video (canal y fecha), no con la URL.
- Directos: se usa la grabación (VOD) cuando el directo termina; uno en curso se reintenta luego.
- La descarga la hace yt-dlp (necesita Deno para YouTube); el tamaño se limita.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .sources import SourceError, safe_name

PLATFORM_HOSTS = {
    "youtube": ("youtube.com", "youtu.be"),
    "twitch": ("twitch.tv",),
    "kick": ("kick.com",),
}
_RESERVED = {"watch", "shorts", "live", "playlist", "videos", "streams", "channel", "c", "user", "embed",
             "results", "feed", "clip", "directory", "settings", "search", "categories", "following"}


class LiveNotFinished(SourceError):
    """El directo sigue en curso: se reintenta cuando haya grabación."""


def platform_of(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for name, hosts in PLATFORM_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return name
    return None


def canonical(url: str) -> dict[str, str] | None:
    """Reduce un enlace a lo que identifica: {platform, video} o {platform, channel}."""
    p = urlparse(url.strip())
    if p.scheme not in ("https", "http") or not p.hostname:
        return None
    plat = platform_of(url)
    if plat is None:
        return None
    parts = [x for x in p.path.split("/") if x]
    host = p.hostname.lower()
    if plat == "youtube":
        if host.endswith("youtu.be") and parts:
            return {"platform": plat, "video": parts[0]}
        q = parse_qs(p.query)
        if parts[:1] == ["watch"] and q.get("v"):
            return {"platform": plat, "video": q["v"][0]}
        if parts[:1] in (["shorts"], ["live"], ["embed"]) and len(parts) > 1:
            return {"platform": plat, "video": parts[1]}
        if parts[:1] == ["playlist"] and q.get("list"):
            return {"platform": plat, "playlist": q["list"][0]}
        if parts and parts[0].startswith("@"):
            return {"platform": plat, "channel": parts[0].lower()}
        if parts[:1] in (["channel"], ["c"], ["user"]) and len(parts) > 1:
            return {"platform": plat, "channel": parts[1].lower()}
        return None
    if plat == "twitch":
        if parts[:1] == ["videos"] and len(parts) > 1:
            return {"platform": plat, "video": parts[1]}
        if parts and parts[0].lower() not in _RESERVED:
            if len(parts) > 2 and parts[1] == "clip":
                return None  # clips de otros usuarios: fuera
            return {"platform": plat, "channel": parts[0].lower()}
        return None
    if plat == "kick":
        if parts and parts[0].lower() not in _RESERVED:
            if len(parts) > 2 and parts[1] == "videos":
                return {"platform": plat, "video": parts[2], "channel": parts[0].lower()}
            return {"platform": plat, "channel": parts[0].lower()}
    return None


_LINK = re.compile(r"https?://(?:www\.|m\.)?(?:youtube\.com|youtu\.be|twitch\.tv|kick\.com)/[^\s\"'<>)\]]+", re.I)


def links_in(text: str) -> list[str]:
    out = []
    for m in _LINK.finditer(text or ""):
        url = m.group(0).rstrip(".,;:!?")
        if canonical(url) and url not in out:
            out.append(url)
    return out[:20]


def channel_listing_urls(url: str) -> list[str]:
    """Pestañas donde buscar videos nuevos de un canal autorizado."""
    c = canonical(url)
    if not c:
        return []
    if "playlist" in c:
        return [f"https://www.youtube.com/playlist?list={c['playlist']}"]
    if "channel" not in c or "video" in c:
        return []
    ch = c["channel"]
    if c["platform"] == "youtube":
        base = f"https://www.youtube.com/{ch}" if ch.startswith("@") else f"https://www.youtube.com/channel/{ch}"
        return [base + "/videos", base + "/streams"]
    if c["platform"] == "twitch":
        return [f"https://www.twitch.tv/{ch}/videos?filter=archives&sort=time"]
    return [f"https://kick.com/{ch}/videos"]


def _identities(info: dict) -> set[str]:
    ids = set()
    for key in ("channel_url", "uploader_url", "channel_id", "uploader_id", "channel", "uploader"):
        v = info.get(key)
        if not v:
            continue
        v = str(v).strip()
        c = canonical(v) if v.startswith("http") else None
        if c and "channel" in c:
            ids.add(c["channel"])
        low = v.lower()
        ids.add(low)
        if not low.startswith("@") and key in ("uploader_id", "channel"):
            ids.add("@" + low.replace(" ", ""))
    return ids


def authorized(url: str, info: dict, allowed: list[str]) -> bool:
    """¿El video (con sus metadatos reales) está autorizado por la lista del brief?"""
    mine = canonical(url) or {}
    vid = str(info.get("id") or mine.get("video") or "")
    who = _identities(info)
    playlist = str(info.get("playlist_id") or "")
    for a in allowed:
        c = canonical(a)
        if not c or c["platform"] != (mine.get("platform") or c["platform"]):
            continue
        if "video" in c and vid and c["video"] == vid:
            return True
        if "playlist" in c and playlist == c["playlist"]:
            return True
        if "channel" in c and "video" not in c and c["channel"] in who:
            return True
    return False


def video_date(info: dict) -> date | None:
    for key in ("release_timestamp", "timestamp"):
        ts = info.get(key)
        if isinstance(ts, (int, float)) and ts > 0:
            return datetime.fromtimestamp(ts, UTC).date()
    d = info.get("upload_date") or info.get("release_date")
    if isinstance(d, str) and re.fullmatch(r"\d{8}", d):
        return date(int(d[:4]), int(d[4:6]), int(d[6:]))
    return None


def in_range(d: date | None, start: str | None, end: str | None) -> bool:
    if not start and not end:
        return True
    if d is None:
        return False  # si el brief pide fechas y no sabemos la del video, no se arriesga
    if start and d < date.fromisoformat(start):
        return False
    return not (end and d > date.fromisoformat(end))


def check(url: str, info: dict, rules: dict) -> None:
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise LiveNotFinished("El directo sigue en curso; se usará la grabación cuando termine")
    if not authorized(url, info, rules.get("source_channels") or []):
        raise SourceError("Este canal o video no está autorizado en el brief de la campaña")
    if not in_range(video_date(info), rules.get("source_from"), rules.get("source_to")):
        raise SourceError("El video está fuera de las fechas que pide la campaña")


def _js_runtime() -> dict[str, Any]:
    """Deno para los retos de YouTube. El servicio puede arrancar con un PATH viejo: se busca también
    donde lo deja winget."""
    import os
    import shutil
    path = shutil.which("deno")
    if not path:
        base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet"
        cands = [base / "Links" / "deno.exe", *sorted(base.glob("Packages/DenoLand.Deno*/deno.exe"))]
        path = next((str(c) for c in cands if c.is_file()), None)
    return {"js_runtimes": {"deno": {"path": path}}} if path else {}


def _ydl_opts(max_bytes: int, out: str | None = None) -> dict[str, Any]:
    opts: dict[str, Any] = {"quiet": True, "no_warnings": True, "noplaylist": True, "max_filesize": max_bytes,
                            "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
                            "merge_output_format": "mp4", "retries": 3, "socket_timeout": 30}
    if out:
        opts["outtmpl"] = out
    opts.update(_js_runtime())
    return opts


def extract(url: str, *, flat: bool = False, limit: int = 15) -> dict:
    import yt_dlp
    opts: dict[str, Any] = {"quiet": True, "no_warnings": True, "skip_download": True, **_js_runtime()}
    if flat:
        opts.update(extract_flat="in_playlist", playlistend=limit)
    else:
        opts["noplaylist"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.sanitize_info(ydl.extract_info(url, download=False))


def download(url: str, rules: dict, dest_dir: Path, max_bytes: int, *, extractor=extract) -> tuple[Path, dict]:
    """Comprueba canal y fecha con los metadatos reales y luego descarga (bloqueante)."""
    info = extractor(url)
    check(url, info, rules)
    import yt_dlp
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{uuid.uuid4().hex[:10]}-{safe_name(str(info.get('title') or 'video'))}"
    with yt_dlp.YoutubeDL(_ydl_opts(max_bytes, str(dest_dir / (stem + ".%(ext)s")))) as ydl:
        ydl.download([info.get("webpage_url") or url])
    files = [p for p in dest_dir.glob(stem + ".*") if not p.name.endswith((".part", ".ytdl"))]
    if not files:
        raise SourceError("La descarga no produjo ningún archivo (¿supera el tamaño máximo?)")
    return files[0], info


def new_videos(channel_url: str, rules: dict, known: set[str], *, extractor=extract, limit: int = 15) -> list[str]:
    """Videos recientes de un canal autorizado que aún no tenemos (sin descargar nada)."""
    found: list[str] = []
    for listing in channel_listing_urls(channel_url):
        try:
            data = extractor(listing, flat=True, limit=limit)
        except Exception:  # noqa: BLE001 - una pestaña que no existe (p. ej. sin directos) no rompe el resto
            continue
        for e in data.get("entries") or []:
            url = e.get("url") or e.get("webpage_url")
            if not url or url in known or url in found:
                continue
            if not url.startswith("http"):
                continue
            d = video_date(e)
            if d is not None and not in_range(d, rules.get("source_from"), rules.get("source_to")):
                continue
            found.append(url)
    return found
