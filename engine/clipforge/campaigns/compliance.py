"""Cumplidor de reglas: antes de publicar, el clip, el texto y la cuenta deben cumplir el brief.

Lo que se puede arreglar solo (añadir texto obligatorio, hashtags o menciones) se
arregla; lo demás bloquea la publicación con un motivo claro.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from .rules import Rules

TITLE_MAX = 100
DESC_MAX = {"youtube": 5000, "instagram": 2200}
FORMAT_PLATFORM = {"short": "youtube", "normal": "youtube", "reel": "instagram"}


@dataclass
class Verdict:
    ok: bool
    title: str
    description: str
    fixed: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def contains(haystack: str, needle: str) -> bool:
    return _norm(needle).strip() in _norm(haystack)


def check(rules: Rules, *, platform: str, fmt: str, duration: float, title: str, description: str,
          account_language: str | None = None, campaign_language: str | None = None) -> Verdict:
    v = Verdict(ok=True, title=title.strip(), description=description.strip())
    if rules.platforms and platform not in rules.platforms:
        v.blocked.append(f"La campaña no paga en {platform} (solo {', '.join(rules.platforms)})")
    if FORMAT_PLATFORM.get(fmt) != platform:
        v.blocked.append(f"El formato {fmt} no es de {platform}")
    if rules.min_duration and duration + 0.05 < rules.min_duration:
        v.blocked.append(f"Dura {duration:.0f} s y la campaña pide mínimo {rules.min_duration:.0f} s")
    if rules.max_duration and duration > rules.max_duration + 0.05:
        v.blocked.append(f"Dura {duration:.0f} s y la campaña permite máximo {rules.max_duration:.0f} s")
    lang = rules.language or campaign_language
    if lang and account_language and lang != account_language:
        v.blocked.append(f"La campaña es en {lang} y la cuenta publica en {account_language}")

    for needle in rules.title_must_include:
        if not contains(v.title, needle):
            candidate = f"{v.title} {needle}".strip()
            if len(candidate) <= TITLE_MAX:
                v.title = candidate
                v.fixed.append(f"Título: añadido «{needle}»")
            else:
                v.blocked.append(f"El título debe incluir «{needle}» y no cabe")

    extra: list[str] = []
    for text in rules.required_text:
        if not contains(v.description, text):
            extra.append(text)
            v.fixed.append(f"Descripción: añadido texto obligatorio «{text[:40]}»")
    tags = [t for t in [*rules.required_mentions, *rules.required_hashtags] if not contains(v.description, t)]
    if tags:
        v.fixed.append("Descripción: añadidos " + " ".join(tags))
    if extra or tags:
        parts = [v.description] if v.description else []
        parts += extra
        if tags:
            parts.append(" ".join(tags))
        v.description = "\n\n".join(parts)
    limit = DESC_MAX.get(platform, 2200)
    if len(v.description) > limit:
        v.blocked.append(f"La descripción supera {limit} caracteres al añadir lo obligatorio")
    if platform == "instagram" and v.description.count("#") > 30:
        v.blocked.append("Instagram admite como máximo 30 hashtags")
    v.ok = not v.blocked
    return v
