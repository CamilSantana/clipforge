"""Radar de tendencias y ADN de estilo.

- Mira lo que funciona en Shorts de tu nicho con la API oficial de YouTube (búsqueda +
  estadísticas públicas). No descarga videos ni copia contenido: solo aprende rasgos de
  estilo ("genes": duración, emojis, mayúsculas, preguntas, hashtags, hora).
- Cada clip propio sale con una combinación de genes: 80 % lo que mejor funciona
  (Thompson sampling sobre Beta(victorias, derrotas)) y 20 % exploración.
- El brief de la campaña siempre manda: un gen nunca rompe una regla.
"""

from __future__ import annotations

import random
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select

from ..storage.models import StyleGene, utcnow

API = "https://www.googleapis.com/youtube/v3"
EXPLORE = 0.20

# Genes que el editor puede controlar hoy y sus valores posibles.
CONTROLLABLE = {
    "subtitulos_mayusculas": ["si", "no"],
    "palabras_por_bloque": ["2", "3", "4"],
    "emojis": ["si", "no"],
    "gancho_adelantado": ["si", "no"],
    "duracion": ["15-25", "25-40", "40-60"],
    "titulo": ["pregunta", "afirmacion", "numero"],
}
DURATION_RANGES = {"15-25": (15, 25), "25-40": (25, 40), "40-60": (40, 60)}


def iso_duration(value: str) -> float:
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value or "")
    if not m:
        return 0.0
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def has_emoji(text: str) -> bool:
    return any(unicodedata.category(c) == "So" for c in text)


def duration_bucket(sec: float) -> str:
    return "15-25" if sec < 25 else "25-40" if sec < 40 else "40-60" if sec <= 60 else "60+"


def title_style(title: str) -> str:
    if "?" in title or "¿" in title:
        return "pregunta"
    if re.search(r"\d", title):
        return "numero"
    return "afirmacion"


def genes_of(video: dict) -> dict[str, str]:
    sn, cd = video.get("snippet", {}), video.get("contentDetails", {})
    title = sn.get("title", "")
    words = [w for w in re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}", title)]
    caps = sum(1 for w in words if w.isupper()) / max(len(words), 1)
    tags = len(re.findall(r"#\w+", title + " " + sn.get("description", "")[:500]))
    hour = datetime.fromisoformat(sn.get("publishedAt", "1970-01-01T00:00:00+00:00").replace("Z", "+00:00")).hour
    return {
        "duracion": duration_bucket(iso_duration(cd.get("duration", ""))),
        "emojis": "si" if has_emoji(title) else "no",
        "titulo": title_style(title),
        "titulo_mayusculas": "si" if caps >= 0.3 else "no",
        "hashtags": "0" if tags == 0 else "1-3" if tags <= 3 else "4+",
        "hora_utc": f"{hour // 3 * 3:02d}-{hour // 3 * 3 + 3:02d}",
    }


def velocity(video: dict, now: datetime) -> float:
    views = int(video.get("statistics", {}).get("viewCount", 0) or 0)
    pub = datetime.fromisoformat(video["snippet"]["publishedAt"].replace("Z", "+00:00"))
    return views / max((now - pub).total_seconds() / 3600, 1.0)


async def fetch_trending(http: httpx.AsyncClient, token: str, keyword: str, language: str,
                         days: int = 7, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    params = {"part": "snippet", "type": "video", "videoDuration": "short", "order": "viewCount",
              "maxResults": 25, "q": keyword[:100], "relevanceLanguage": language,
              "publishedAfter": (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if language == "en":
        params["regionCode"] = "US"
    headers = {"Authorization": f"Bearer {token}"}
    r = await http.get(f"{API}/search", params=params, headers=headers)
    r.raise_for_status()
    ids = [i["id"]["videoId"] for i in r.json().get("items", []) if i.get("id", {}).get("videoId")]
    if not ids:
        return []
    r = await http.get(f"{API}/videos", params={"part": "snippet,contentDetails,statistics", "id": ",".join(ids)},
                       headers=headers)
    r.raise_for_status()
    return [v for v in r.json().get("items", []) if iso_duration(v.get("contentDetails", {}).get("duration", "")) <= 180]


def learn_trends(db, videos: list[dict], scope: str, now: datetime | None = None) -> dict[str, dict[str, float]]:
    """Suma a cada gen lo visto; los videos más rápidos (cuartil alto) cuentan como victoria."""
    now = now or datetime.now(UTC)
    if not videos:
        return {}
    ranked = sorted(videos, key=lambda v: velocity(v, now), reverse=True)
    top = {id(v) for v in ranked[: max(1, len(ranked) // 4)]}
    summary: dict[str, dict[str, float]] = {}
    for v in ranked:
        win = id(v) in top
        for gene, value in genes_of(v).items():
            row = db.scalar(select(StyleGene).where(StyleGene.gene == gene, StyleGene.value == value,
                                                    StyleGene.scope == scope))
            if row is None:
                row = StyleGene(gene=gene, value=value, scope=scope, wins=1.0, losses=1.0, seen=0)
                db.add(row)
            row.seen += 1
            # Las tendencias ajenas pesan la mitad que tus propios resultados.
            if win:
                row.wins += 0.5
            else:
                row.losses += 0.5 / 3
            row.updated_at = utcnow()
            summary.setdefault(gene, {}).setdefault(value, 0)
            summary[gene][value] += 1
    return summary


def choose_style(db, scopes: list[str], rng: random.Random | None = None,
                 explore: float = EXPLORE) -> dict[str, Any]:
    """Elige genes para un clip: Thompson sampling (80 %) o exploración (20 %)."""
    rng = rng or random.Random()
    chosen: dict[str, str] = {}
    explored: list[str] = []
    for gene, values in CONTROLLABLE.items():
        if rng.random() < explore:
            chosen[gene] = rng.choice(values)
            explored.append(gene)
            continue
        best, best_draw = values[0], -1.0
        for value in values:
            a = b = 1.0
            for row in db.scalars(select(StyleGene).where(StyleGene.gene == gene, StyleGene.value == value,
                                                          StyleGene.scope.in_(scopes))):
                a += row.wins - 1
                b += row.losses - 1
            draw = rng.betavariate(max(a, 0.01), max(b, 0.01))
            if draw > best_draw:
                best, best_draw = value, draw
        chosen[gene] = best
    return {"genes": chosen, "explored": explored}


def summary(db, scope_prefix: str = "") -> list[dict]:
    q = select(StyleGene)
    if scope_prefix:
        q = q.where(StyleGene.scope.startswith(scope_prefix))
    rows = db.scalars(q).all()
    out: dict[tuple[str, str], dict] = {}
    for r in rows:
        key = (r.gene, r.value)
        item = out.setdefault(key, {"gene": r.gene, "value": r.value, "wins": 0.0, "losses": 0.0, "seen": 0})
        item["wins"] += r.wins - 1
        item["losses"] += r.losses - 1
        item["seen"] += r.seen
    for item in out.values():
        item["rate"] = round((item["wins"] + 1) / (item["wins"] + item["losses"] + 2), 3)
    return sorted(out.values(), key=lambda i: (i["gene"], -i["rate"]))
