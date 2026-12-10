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
            elif f.name == "max_duration":
                setattr(out, f.name, min(filter(None, [a, b]), default=None))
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
    r.required_mentions = sorted(set(re.findall(r"(?<![\w.])@[\w.\d_]{2,30}", text)), key=str.lower)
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
    return r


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
    r.title_must_include = short(r.title_must_include, 3, 100)
    r.forbidden = short(r.forbidden, 10, 80)
    r.notes = short(r.notes, 10, 300)
    for name, lo, hi in (("min_duration", 1, 600), ("max_duration", 3, 3600), ("min_views", 0, 10**8)):
        v = getattr(r, name)
        if v is not None and not lo <= v <= hi:
            setattr(r, name, None)
    return r
