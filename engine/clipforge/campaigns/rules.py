"""Reglas de una campaña y lector de briefs.

El brief es texto ajeno: se lee con expresiones regulares y, si Ollama está, con
Qwen3 usando un esquema JSON estricto. Las dos lecturas se combinan; lo que diga el
brief manda sobre las plantillas y las tendencias.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field, fields

PLATFORM_WORDS = {
    "youtube": ["youtube", "shorts", "yt"],
    "instagram": ["instagram", "reels", "ig"],
    "tiktok": ["tiktok", "tik tok"],
    "x": ["twitter", " x "],
}


@dataclass
class Rules:
    required_text: list[str] = field(default_factory=list)      # frases que deben ir en la descripción
    required_hashtags: list[str] = field(default_factory=list)
    required_mentions: list[str] = field(default_factory=list)
    title_must_include: list[str] = field(default_factory=list)
    min_duration: float | None = None
    max_duration: float | None = None
    min_views: int | None = None
    platforms: list[str] = field(default_factory=list)
    language: str | None = None
    template: str | None = None          # blur | fill | split si el brief marca el layout
    forbidden: list[str] = field(default_factory=list)  # p. ej. "voz IA", "borrar clips"
    notes: list[str] = field(default_factory=list)
    # Fuentes que la campaña autoriza (canales/videos/listas de YouTube, Twitch, Kick) y fechas.
    source_channels: list[str] = field(default_factory=list)
    source_from: str | None = None       # AAAA-MM-DD
    source_to: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> Rules:
        data = data or {}
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})

    def merge(self, other: Rules) -> Rules:
        """Une dos lecturas: listas sin duplicados; en números gana el más estricto."""
        out = Rules()
        for f in fields(Rules):
            a, b = getattr(self, f.name), getattr(other, f.name)
            if isinstance(a, list):
                seen, merged = set(), []
                for item in [*a, *b]:
                    key = str(item).strip().lower()
                    if key and key not in seen:
                        seen.add(key)
                        merged.append(item)
                setattr(out, f.name, merged)
            elif f.name in {"min_duration", "min_views"}:
                setattr(out, f.name, max(filter(None, [a, b]), default=None))
            elif f.name in {"max_duration", "source_to"}:
                setattr(out, f.name, min(filter(None, [a, b]), default=None))
            elif f.name == "source_from":
                setattr(out, f.name, max(filter(None, [a, b]), default=None))
            else:
                setattr(out, f.name, a or b)
        return out


def brief_hash(text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", text.strip()).encode()).hexdigest()


def _seconds(num: str, unit: str) -> float:
    n = float(num.replace(",", "."))
    return n * 60 if unit.lower().startswith(("m",)) else n


def parse_brief(text: str) -> Rules:
    """Lectura con reglas (sin IA). Cubre los patrones típicos de Clipeamos/Content Rewards."""
    r = Rules()
    low = f" {text.lower()} "
    r.required_hashtags = sorted(set(re.findall(r"(?<![\w&])#[\w\dáéíóúñü_]{2,40}", text)), key=str.lower)
    r.required_mentions = sorted(set(re.findall(r"(?<![\w./])@[\w.\d_]{2,30}", text)), key=str.lower)
    for m in re.finditer(r"(?:texto|text|caption|descripci[oó]n|description)[^\n\"“]{0,60}?(?:obligatori\w*|requerid\w*|required|must include|debe(?:s)? (?:incluir|poner|llevar))[^\n\"“]{0,30}[\"“]([^\"”\n]{3,200})[\"”]", text, re.I):
        r.required_text.append(m.group(1).strip())
    for m in re.finditer(r"(?:t[ií]tulo|title)[^\n\"“]{0,40}?(?:debe|must|obligatori\w*)[^\n\"“]{0,30}[\"“]([^\"”\n]{2,100})[\"”]", text, re.I):
        r.title_must_include.append(m.group(1).strip())
    unit = r"(s|seg|segs|segundos|sec|secs|seconds|m|min|mins|minutos|minutes)\b"
    mins = [_seconds(n, u) for n, u in re.findall(
        r"(?:m[ií]nim[oa]|min(?:imum)?|al menos|at least)\s*(?:de\s*|:\s*)?(\d+(?:[.,]\d+)?)\s*" + unit, low)]
    maxs = [_seconds(n, u) for n, u in re.findall(
        r"(?:m[aá]xim[oa]|max(?:imum)?|no m[aá]s de|up to|no longer than)\s*(?:de\s*|:\s*)?(\d+(?:[.,]\d+)?)\s*" + unit, low)]
    if mins:
        r.min_duration = max(mins)
    if maxs:
        r.max_duration = min(maxs)
    views = re.search(r"(?:m[ií]nim[oa]|min(?:imum)?|al menos|at least)\s*(?:de\s*)?([\d.,]+)\s*(k|mil)?\s*(?:vistas|views|visualizaciones)", low)
    if views:
        n = float(views.group(1).replace(".", "").replace(",", "."))
        r.min_views = int(n * 1000 if views.group(2) else n)
    r.platforms = [p for p, words in PLATFORM_WORDS.items() if any(w in low for w in words)]
    if re.search(r"\b(?:en ingl[eé]s|in english|english only)\b", low):
        r.language = "en"
    elif re.search(r"\b(?:en español|in spanish)\b", low):
        r.language = "es"
    if re.search(r"(?:c[aá]mara|facecam|webcam)[^.\n]{0,40}(?:arriba|top)", low):
        r.template = "split"
    forbidden = {
        "voz IA": r"(?:voz|voces|voice)s?\s*(?:de\s*)?(?:ia|ai|artificial)",
        "borrar clips": r"(?:no|prohibido|never|don't)\s*(?:\w+\s){0,3}(?:borrar|eliminar|delete)",
        "música con copyright": r"(?:m[uú]sica|music)\s*(?:con\s*)?copyright",
        "reutilizar clips de otros": r"(?:reupload|resubir|clips de otros|other (?:clippers|people)'?s? clips)",
    }
    r.forbidden = [name for name, pat in forbidden.items() if re.search(pat, low)]
    from ..clips.platform import links_in
    r.source_channels = links_in(text)
    r.source_from, r.source_to = date_range(text)
    return r


_MONTHS = {
    "jan": 1, "january": 1, "enero": 1, "feb": 2, "february": 2, "febrero": 2, "mar": 3, "march": 3, "marzo": 3,
    "apr": 4, "april": 4, "abril": 4, "may": 5, "mayo": 5, "jun": 6, "june": 6, "junio": 6, "jul": 7,
    "july": 7, "julio": 7, "aug": 8, "august": 8, "agosto": 8, "sep": 9, "sept": 9, "september": 9,
    "septiembre": 9, "setiembre": 9, "oct": 10, "october": 10, "octubre": 10, "nov": 11, "november": 11,
    "noviembre": 11, "dec": 12, "december": 12, "diciembre": 12,
}
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_ORD = r"(?:st|nd|rd|th)?"
_DATE = re.compile(
    rf"\b(?:(?P<m1>{_MON})\.?\s+(?P<d1>\d{{1,2}}){_ORD}(?:,?\s+(?P<y1>20\d\d))?"
    rf"|(?P<d2>\d{{1,2}}){_ORD}\s+(?:de\s+|of\s+)?(?P<m2>{_MON})\.?(?:,?\s+(?:de\s+)?(?P<y2>20\d\d))?"
    rf"|(?P<y3>20\d\d)-(?P<m3>\d{{1,2}})-(?P<d3>\d{{1,2}})"
    rf"|(?P<a4>\d{{1,2}})[./](?P<b4>\d{{1,2}})[./](?P<y4>\d{{2,4}}))\b", re.I)
_SOURCE_CTX = re.compile(r"(stream|vod|video|episod|content|contenido|clip|live|directo|transmisi|upload|subid|"
                         r"posted|published|publicad|from|since|desde|between|entre|after|despu)", re.I)


def _to_date(m: re.Match, today) -> object | None:
    from datetime import date
    g = m.groupdict()
    try:
        if g["m1"] or g["m2"]:
            mon = _MONTHS[(g["m1"] or g["m2"]).lower()]
            day = int(g["d1"] or g["d2"])
            year = int(g["y1"] or g["y2"] or 0)
        elif g["y3"]:
            year, mon, day = int(g["y3"]), int(g["m3"]), int(g["d3"])
        else:
            a, b, y = int(g["a4"]), int(g["b4"]), int(g["y4"])
            mon, day = (b, a) if a > 12 else (a, b)  # CR escribe en formato EE. UU. (mes.día.año)
            year = y + 2000 if y < 100 else y
        if not year:
            year = today.year
            if (date(year, mon, day) - today).days > 60:  # "Dec 6" leído en enero = el año pasado
                year -= 1
        return date(year, mon, day)
    except (ValueError, KeyError):
        return None


def date_range(text: str, today=None) -> tuple[str | None, str | None]:
    """Fechas de las que debe salir el material ("from Dec 1 to Dec 6", "Stream 11.6.26", "desde el 3 de enero")."""
    from datetime import date
    today = today or date.today()
    for sentence in re.split(r"(?<=[.!?\n])\s+", text or ""):
        if not _SOURCE_CTX.search(sentence):
            continue
        hits = [(m, _to_date(m, today)) for m in _DATE.finditer(sentence)]
        hits = [(m, d) for m, d in hits if d is not None]
        if not hits:
            continue
        low = sentence.lower()
        first_m, first = hits[0]
        if len(hits) >= 2:
            between = low[first_m.end():hits[1][0].start()]
            if re.search(r"\b(to|until|till|through|thru|and|al|hasta|y|a)\b|[-–]", between):
                a, b = sorted([first, hits[1][1]])
                return a.isoformat(), b.isoformat()
        before = low[max(0, first_m.start() - 25):first_m.start()]
        if re.search(r"\b(since|after|from|starting(?: on)?|desde(?: el)?|a partir del?|despu[eé]s del?)\s*$", before):
            return first.isoformat(), None
        if re.search(r"\b(before|until|hasta(?: el)?|antes del?)\s*$", before):
            return None, first.isoformat()
        return first.isoformat(), first.isoformat()
    return None, None


BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "required_text": {"type": "array", "items": {"type": "string"}},
        "required_hashtags": {"type": "array", "items": {"type": "string"}},
        "required_mentions": {"type": "array", "items": {"type": "string"}},
        "title_must_include": {"type": "array", "items": {"type": "string"}},
        "min_duration": {"type": ["number", "null"]},
        "max_duration": {"type": ["number", "null"]},
        "min_views": {"type": ["integer", "null"]},
        "platforms": {"type": "array", "items": {"type": "string", "enum": ["youtube", "instagram", "tiktok", "x"]}},
        "language": {"type": ["string", "null"], "enum": ["es", "en", None]},
        "template": {"type": ["string", "null"], "enum": ["blur", "fill", "split", None]},
        "forbidden": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "array", "items": {"type": "string"}},
        "source_from": {"type": ["string", "null"], "description": "AAAA-MM-DD: el material debe ser de esta fecha o posterior"},
        "source_to": {"type": ["string", "null"], "description": "AAAA-MM-DD: el material debe ser de esta fecha o anterior"},
    },
    "required": ["required_text", "required_hashtags", "platforms", "forbidden", "notes"],
}


def sanitize(r: Rules) -> Rules:
    """Limpia lo que venga de la IA: tamaños razonables y formatos válidos."""
    def short(items, n=10, size=200):
        return [str(i).strip()[:size] for i in items if str(i).strip()][:n]
    r.required_text = short(r.required_text, 5)
    r.required_hashtags = [h if h.startswith("#") else f"#{h}" for h in short(r.required_hashtags, 15, 40)]
    r.required_hashtags = [h for h in r.required_hashtags if re.fullmatch(r"#[\w\dáéíóúñü_]{2,40}", h)]
    r.required_mentions = [m if m.startswith("@") else f"@{m}" for m in short(r.required_mentions, 10, 31)]
    r.required_mentions = [m for m in r.required_mentions if re.fullmatch(r"@[\w.]{2,30}", m)]
    r.title_must_include = short(r.title_must_include, 3, 100)
    r.forbidden = short(r.forbidden, 10, 80)
    r.notes = short(r.notes, 10, 300)
    r.source_channels = []  # los canales solo salen del texto del brief (links_in), nunca de la IA
    for name in ("source_from", "source_to"):
        v = getattr(r, name)
        if v is not None and not (isinstance(v, str) and re.fullmatch(r"20\d\d-\d\d-\d\d", v)):
            setattr(r, name, None)
    for name, lo, hi in (("min_duration", 1, 600), ("max_duration", 3, 3600), ("min_views", 0, 10**8)):
        v = getattr(r, name)
        if v is not None and not lo <= v <= hi:
            setattr(r, name, None)
    return r
