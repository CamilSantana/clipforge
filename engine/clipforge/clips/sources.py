"""Entrada de videos autorizados: archivos propios/de campaña o enlaces de descarga directa.

- Archivos: solo desde la carpeta inbox de ClipForge (limo deja ahí el material).
- Enlaces: solo https a archivos (Drive, Dropbox, enlaces de campaña). Se bloquean IP
  privadas o locales (SSRF), se limita el tamaño y se revalida cada redirección.
- No se descargan videos de YouTube, Twitch, Kick, TikTok o Instagram: sus condiciones
  lo prohíben. Para eso se usa el material que da la campaña o el propio creador.
"""

from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
BLOCKED_PLATFORMS = ("youtube.com", "youtu.be", "twitch.tv", "kick.com", "tiktok.com", "instagram.com",
                     "facebook.com", "fb.watch", "x.com", "twitter.com")


class SourceError(ValueError):
    pass


def safe_name(name: str) -> str:
    stem = re.sub(r"[^\w\-. ]+", "_", Path(name).stem)[:60].strip(" ._") or "video"
    return stem


def import_from_inbox(inbox: Path, relative: str, dest_dir: Path) -> Path:
    root = inbox.resolve()
    src = (root / relative).resolve()
    if not src.is_relative_to(root) or not src.is_file():
        raise SourceError("El archivo debe estar dentro de la carpeta inbox de ClipForge")
    if src.suffix.lower() not in VIDEO_EXT:
        raise SourceError("Formato no admitido (mp4, mov, mkv, webm, m4v)")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{uuid.uuid4().hex[:10]}-{safe_name(src.name)}{src.suffix.lower()}"
    shutil.move(str(src), dest)  # se mueve: no duplica gigas en el disco
    return dest


def extract_zip_videos(archive: Path, dest_dir: Path, max_bytes: int, limit: int = 10) -> list[Path]:
    """Saca solo los videos de un .zip (carpeta compartida de Dropbox/Drive): sin rutas peligrosas,
    con límite de tamaño total y de cantidad. Devuelve las rutas extraídas."""
    import zipfile
    out: list[Path] = []
    total = 0
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            name = Path(info.filename.replace("\\", "/")).name
            if info.is_dir() or not name or name.startswith(".") or Path(name).suffix.lower() not in VIDEO_EXT:
                continue
            total += info.file_size
            if total > max_bytes:
                raise SourceError("La carpeta de material supera el tamaño máximo permitido")
            dest = dest_dir / f"{uuid.uuid4().hex[:10]}-{safe_name(Path(name).stem)}{Path(name).suffix.lower()}"
            with zf.open(info) as src, open(dest, "wb") as fh:
                shutil.copyfileobj(src, fh, 1024 * 1024)
            out.append(dest)
            if len(out) >= limit:
                break
    return out


def normalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise SourceError("Solo se aceptan enlaces https")
    if parsed.username or parsed.password:
        raise SourceError("El enlace no puede llevar usuario ni contraseña")
    host = parsed.hostname.lower()
    if any(host == b or host.endswith("." + b) for b in BLOCKED_PLATFORMS):
        raise SourceError("Los videos de plataformas (YouTube, Twitch, Kick, TikTok, IG...) no se descargan: "
                          "sus condiciones lo prohíben. Usa el material de la campaña o tu propio archivo.")
    m = re.match(r"^/file/d/([\w-]+)", parsed.path)
    if host == "drive.google.com" and (m or "id" in parse_qs(parsed.query)):
        file_id = m.group(1) if m else parse_qs(parsed.query)["id"][0]
        return "https://drive.usercontent.google.com/download?" + urlencode(
            {"id": file_id, "export": "download", "confirm": "t"})
    if host.endswith("dropbox.com"):
        q = parse_qs(parsed.query)
        q["dl"] = ["1"]
        return urlunparse(parsed._replace(query=urlencode(q, doseq=True)))
    return url.strip()


def check_public_host(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SourceError("No se pudo resolver el dominio del enlace") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise SourceError("El enlace apunta a una red privada o local; bloqueado por seguridad")


async def download(url: str, dest_dir: Path, max_bytes: int, http: httpx.AsyncClient | None = None,
                   resolve_check=check_public_host) -> Path:
    url = normalize_url(url)
    client = http or httpx.AsyncClient(timeout=httpx.Timeout(30, read=120), follow_redirects=False)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for _ in range(5):  # redirecciones revalidadas una a una
        host = urlparse(url).hostname or ""
        resolve_check(host)
        async with client.stream("GET", url, headers={"User-Agent": "ClipForge/0.2"}) as resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                nxt = resp.headers.get("location", "")
                url = str(httpx.URL(url).join(nxt))
                if urlparse(url).scheme != "https":
                    raise SourceError("La redirección no es https")
                continue
            if resp.status_code != 200:
                raise SourceError(f"El servidor respondió {resp.status_code}")
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype.startswith("text/"):
                raise SourceError("El enlace no es un archivo de video (¿página de vista previa o privado?)")
            length = int(resp.headers.get("content-length", 0) or 0)
            if length > max_bytes:
                raise SourceError("El archivo supera el tamaño máximo permitido")
            name = _filename(resp.headers.get("content-disposition", ""), url)
            dest = dest_dir / f"{uuid.uuid4().hex[:10]}-{safe_name(name)}{Path(name).suffix.lower() or '.mp4'}"
            if dest.suffix not in VIDEO_EXT:
                dest = dest.with_suffix(".mp4")
            part = dest.with_suffix(dest.suffix + ".part")
            total = 0
            try:
                with part.open("wb") as fh:
                    async for chunk in resp.aiter_bytes(1 << 20):
                        total += len(chunk)
                        if total > max_bytes:
                            raise SourceError("El archivo supera el tamaño máximo permitido")
                        fh.write(chunk)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            part.replace(dest)
            return dest
    raise SourceError("Demasiadas redirecciones")


def _filename(disposition: str, url: str) -> str:
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disposition)
    name = m.group(1) if m else Path(urlparse(url).path).name
    return name or "video.mp4"
