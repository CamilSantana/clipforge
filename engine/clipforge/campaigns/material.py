"""Material de campaña en enlaces públicos (Drive, Dropbox, archivos de video directos).

- Archivo de Drive o Dropbox: se importa tal cual (sources.download valida https, SSRF y tamaño).
- Carpeta pública de Drive: se lista con la vista incrustada pública (sin clave ni sesión) y
  se toman solo los archivos de video.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

import httpx

from ..clips.sources import VIDEO_EXT, check_public_host

_URL = re.compile(r"https://[^\s\"'<>)\]]+", re.I)
_FOLDER = re.compile(r"drive\.google\.com/(?:drive/(?:u/\d+/)?folders/|embeddedfolderview\?id=)([\w-]{10,})")
_FILE = re.compile(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:[^ ]*&)?id=)([\w-]{10,})")


def material_links(text: str) -> dict[str, list[str]]:
    files, folders = [], []
    for m in _URL.finditer(text or ""):
        url = m.group(0).rstrip(".,;:!?")
        host = (urlparse(url).hostname or "").lower()
        if (f := _FOLDER.search(url)) and f.group(1) not in folders:
            folders.append(f.group(1))
        elif (f := _FILE.search(url)) and f"https://drive.google.com/file/d/{f.group(1)}/view" not in files:
            files.append(f"https://drive.google.com/file/d/{f.group(1)}/view")
        elif host.endswith("dropbox.com") and "/s" in urlparse(url).path and url not in files:
            files.append(url)
        elif any(urlparse(url).path.lower().endswith(ext) for ext in VIDEO_EXT) and url not in files:
            files.append(url)
    return {"files": files[:50], "folders": folders[:10]}


async def drive_folder_videos(folder_id: str, http: httpx.AsyncClient | None = None, limit: int = 40) -> list[str]:
    """Videos de una carpeta pública de Drive (sin bajar nada)."""
    check_public_host("drive.google.com")
    client = http or httpx.AsyncClient(timeout=httpx.Timeout(20), follow_redirects=True)
    try:
        resp = await client.get("https://drive.google.com/embeddedfolderview", params={"id": folder_id},
                                headers={"User-Agent": "ClipForge/0.8"})
        if resp.status_code != 200:
            return []
        html = resp.text
    finally:
        if http is None:
            await client.aclose()
    out = []
    # Cada entrada: <a href="https://drive.google.com/file/d/ID/view..."> ... <div class="flip-entry-title">nombre</div>
    for m in re.finditer(r'href="https://drive\.google\.com/file/d/([\w-]+)/[^"]*"[^>]*>.*?flip-entry-title">([^<]+)<',
                         html, re.S):
        fid, name = m.group(1), m.group(2).strip().lower()
        if any(name.endswith(ext) for ext in VIDEO_EXT):
            url = f"https://drive.google.com/file/d/{fid}/view"
            if url not in out:
                out.append(url)
        if len(out) >= limit:
            break
    return out
