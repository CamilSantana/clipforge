"""Lector de campañas de Content Rewards (Whop) desde su directorio público.

Content Rewards no tiene API. Su página pública /discover (sin login) incluye los datos
de las campañas en el HTML que manda a cualquier visitante (Next.js). Leemos esa página
una vez cada 30 min como mucho, sin cuenta ni cookies, y sacamos solo lo que se ve en
público: nombre, pago por 1.000 vistas, presupuesto total y gastado, plataformas.
Unirse y enviar clips sigue siendo manual (lo exige la plataforma).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

log = logging.getLogger("clipforge.contentrewards")

DISCOVER_URL = "https://contentrewards.com/c/discover"
CAMPAIGN_URL = "https://contentrewards.com/c/campaigns/{id}"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ClipForge/0.7 (+uso personal, 1 lectura cada 30 min)"
MARKERS = ("ratePer1kLabel", "payoutSortRaw", "budgetTotalRaw", "rewardPer1k", "totalBudget")


def _unescape_flight(html: str) -> str:
    """Junta los trozos de self.__next_f.push([1,"..."]) y __NEXT_DATA__ como texto JSON."""
    parts: list[str] = []
    for m in re.finditer(r"self\.__next_f\.push\(\[\d+,\s*(\"(?:[^\"\\]|\\.)*\")\]\)", html):
        try:
            parts.append(json.loads(m.group(1)))
        except ValueError:
            continue
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if m:
        parts.append(m.group(1))
    return "\n".join(parts) or html


def _objects_with(text: str, keys: tuple[str, ...]) -> list[dict]:
    """Objetos JSON que contienen alguna de las claves; busca la llave que los abre."""
    found: list[dict] = []
    seen: set[int] = set()
    dec = json.JSONDecoder()
    for key in keys:
        for m in re.finditer(rf'"{key}\w*"\s*:', text):
            depth, i = 0, m.start()
            while i > 0:
                i -= 1
                ch = text[i]
                if ch == "}":
                    depth += 1
                elif ch == "{":
                    if depth == 0:
                        break
                    depth -= 1
            if i in seen:
                continue
            seen.add(i)
            try:
                obj, _ = dec.raw_decode(text, i)
            except ValueError:
                continue
            if isinstance(obj, dict):
                found.append(obj)
    return found


def _num(v: Any) -> float | None:
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"\d[\d,]*\.?\d*", v)
        if m:
            try:
                return float(m.group(0).replace(",", ""))
            except ValueError:
                return None
    if isinstance(v, dict):
        for k in ("usd", "amount", "value"):
            if k in v:
                return _num(v[k])
    return None


def _first(obj: dict, *names: str) -> Any:
    for n in names:
        if n in obj and obj[n] not in (None, ""):
            return obj[n]
    return None


_MATERIAL = re.compile(
    r"highlight|\bstreams?\b|\bstreamer|\bvods?\b|podcast|episode|\bep\.? ?\d|footage|trailer|interview|"
    r"entrevista|gameplay|repositor|approved (?:clips|folder|content|footage)|content folder|official (?:content|folder|clips)|"
    r"best moments|mejores momentos|stand-?up|live performance|\bclip (?:the|his|her|their|my|our|any|from|official)\b|"
    r"\bclips? of\b|clippea|clipping (?:campaign|army)|\bclip my\b|their videos|his videos|her videos", re.I)
_UGC_SIGNS = re.compile(
    r"\bugc\b|slideshow|carrusel|carousel|original (?:short-form )?(?:videos?|content)|film yourself|faceless|"
    r"per video|create (?:short-form |short |new |\w+ themed )?(?:videos|content)|make (?:original|short-form|short) |"
    r"make (?:your own )?(?:videos|content)|showcas|get creative|in action|"
    r"send (?:gamers|viewers|people) to|show people|end card|proven formats?|create your own ai|use code|download the app|\bour app\b|\bapp that\b|reposting", re.I)


def classify(title: str, description: str = "") -> str:
    """'clipping' si hay material que recortar; 'ugc' si pide crear contenido propio."""
    title_l = title.lower()
    if re.search(r"\bugc\b|slideshow", title_l) and not re.search(r"\bclip", title_l.replace("ugc", "")):
        return "ugc"
    text = re.sub(r"https?://\S+|\b[\w.-]+\.\w{2,4}/\S*", " ", f"{title}\n{description}")
    if _UGC_SIGNS.search(text) and not _MATERIAL.search(text):
        return "ugc"
    return "clipping"


def to_campaign(obj: dict) -> dict | None:
    """Convierte un objeto de la página al formato flexible que entiende map_campaign."""
    if isinstance(obj.get("campaign"), dict):  # {"campaign": {...}, "metrics": {...}}
        obj = obj["campaign"]
    cid = _first(obj, "campaignId", "id", "slug")
    name = _first(obj, "title", "name")
    rate = _num(_first(obj, "payoutSortRaw", "rewardPer1kUsd", "ratePer1kLabel", "rewardPer1k", "rewardRate", "ratePer1k"))
    if cid is None or not name or rate is None:
        return None
    total = _num(_first(obj, "budgetTotalRaw", "totalBudgetUsd", "totalBudget", "budget"))
    spent = _num(_first(obj, "budgetSpentRaw", "budgetSpentUsd", "budgetSpent", "spent"))
    if spent is None and total is not None and _num(obj.get("availableBudgetRaw")) is not None:
        spent = round(total - _num(obj["availableBudgetRaw"]), 2)
    if obj.get("type") not in (None, "cpm"):  # solo campañas que pagan por vistas
        return None
    # CR no marca el tipo de campaña ("category" es el tema). Se decide por el texto: fuera lo que pide
    # contenido propio (UGC, slideshows, promocionar una app/producto) sin material que recortar.
    kind = classify(str(name), str(_first(obj, "description", "requirements", "rules") or ""))
    if kind != "clipping":
        return {"id": str(cid), "title": str(name), "excluded": kind}
    platforms = _first(obj, "platforms", "allowedPlatforms") or []
    if isinstance(platforms, str):
        platforms = re.split(r"[,/|]", platforms)
    platforms = [p.get("name") if isinstance(p, dict) else p for p in platforms]
    status = str(_first(obj, "status") or "active").lower()
    reqs = _first(obj, "requirements", "rules", "description")
    if obj.get("requiresApplication"):
        reqs = "Requiere solicitar acceso en Content Rewards.\n" + str(reqs or "")
    if isinstance(reqs, list):
        reqs = "\n".join(f"- {r}" for r in reqs if r)
    return {
        "id": str(cid), "title": str(name), "status": status, "platforms": platforms,
        "cpm": rate, "budget_total": total, "budget_spent": spent,
        "max_per_clip": (_num(obj["maxPayoutCents"]) / 100 if _num(obj.get("maxPayoutCents")) is not None
                         else _num(_first(obj, "maxPayoutPerClip", "maxPayout", "maxPerClip"))),
        "brief": str(reqs or ""), "url": CAMPAIGN_URL.format(id=cid),
        "category": str(_first(obj, "category", "categoryName") or "")[:40],
    }


def parse_discover(html: str) -> list[dict]:
    text = _unescape_flight(html)
    out: dict[str, dict] = {}
    for obj in _objects_with(text, MARKERS):
        c = to_campaign(obj)
        if c and c["id"] not in out:
            out[c["id"]] = c
    return list(out.values())


async def fetch_campaigns(http: httpx.AsyncClient | None = None) -> list[dict]:
    client = http or httpx.AsyncClient(timeout=httpx.Timeout(30), follow_redirects=True)
    try:
        resp = await client.get(DISCOVER_URL, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
        resp.raise_for_status()
        return parse_discover(resp.text)
    finally:
        if http is None:
            await client.aclose()
