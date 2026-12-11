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


async def drive_folder_videos(folder_id: str, http: httpx.AsyncClient | None = None, limit: int = 40,
                             depth: int = 2) -> list[str]:
    """Videos de una carpeta pública de Drive y sus subcarpetas (hasta `depth` niveles), sin bajar nada."""
    check_public_host("drive.google.com")
    client = http or httpx.AsyncClient(timeout=httpx.Timeout(20), follow_redirects=True)
    out: list[str] = []
    pending, seen = [(folder_id, 0)], set()
    try:
        while pending and len(out) < limit and len(seen) < 12:
            fid, level = pending.pop(0)
            if fid in seen:
                continue
            seen.add(fid)
            resp = await client.get("https://drive.google.com/embeddedfolderview", params={"id": fid},
                                    headers={"User-Agent": "ClipForge/0.8"})
            if resp.status_code != 200:
                continue
            # Cada entrada: <a href="https://drive.google.com/(file/d/ID|drive/folders/ID)..."> ... flip-entry-title">nombre<
            for m in re.finditer(r'href="https://drive\.google\.com/(file/d|drive/folders)/([\w-]+)[^"]*"[^>]*>.*?'
                                 r'flip-entry-title">([^<]+)<', resp.text, re.S):
                kind, eid, name = m.group(1), m.group(2), m.group(3).strip().lower()
                if kind == "drive/folders":
                    if level < depth:
                        pending.append((eid, level + 1))
                elif any(name.endswith(ext) for ext in VIDEO_EXT):
                    url = f"https://drive.google.com/file/d/{eid}/view"
                    if url not in out:
                        out.append(url)
                if len(out) >= limit:
                    break
    finally:
        if http is None:
            await client.aclose()
    return out


_DOC = re.compile(r"docs\.google\.com/document/d/([\w-]{20,})")


def doc_ids(text: str) -> list[str]:
    return list(dict.fromkeys(_DOC.findall(text or "")))[:3]


async def google_doc(doc_id: str, http: httpx.AsyncClient | None = None) -> dict[str, object]:
    """Texto y enlaces de un Google Doc público (exportado como HTML, solo lectura)."""
    import html as _html
    from urllib.parse import parse_qs
    check_public_host("docs.google.com")
    client = http or httpx.AsyncClient(timeout=httpx.Timeout(20), follow_redirects=True)
    try:
        resp = await client.get(f"https://docs.google.com/document/d/{doc_id}/export", params={"format": "html"},
                                headers={"User-Agent": "ClipForge/0.8"})
    finally:
        if http is None:
            await client.aclose()
    if resp.status_code != 200 or "html" not in resp.headers.get("content-type", ""):
        return {"text": "", "links": []}
    body = resp.text[:2_000_000]
    links: list[str] = []
    for href in re.findall(r'href="([^"]+)"', body):
        href = _html.unescape(href)
        if href.startswith("https://www.google.com/url"):  # Google envuelve los enlaces: ?q=destino
            href = (parse_qs(urlparse(href).query).get("q") or [""])[0]
        if href.startswith("https://") and href not in links:
            links.append(href)
    text = re.sub(r"<(?:br|/p|/li|/h\d|/tr)[^>]*>", "\n", body, flags=re.I)
    # Las etiquetas en línea (span) se quitan sin espacio: Docs parte palabras en varios span ("T" + "he").
    text = _html.unescape(re.sub(r"<style.*?</style>|<[^>]+>", "", text, flags=re.S | re.I))
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return {"text": text[:15000], "links": links[:60]}
