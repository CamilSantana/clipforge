"""Temas de canal: cada cuenta publica solo campañas de su tema (gaming, música...).

El tema de una campaña sale de la categoría de Content Rewards (cuando la hay) y del texto
(nombre + brief). Lo que no encaja en ningún tema va a "general".
"""

from __future__ import annotations

import re

TOPICS: dict[str, str] = {
    "gaming": "Gaming",
    "streamers": "Streamers y podcasts",
    "music": "Música",
    "sports": "Deportes",
    "film": "Cine y series",
    "business": "Negocios y finanzas",
    "tech": "Tecnología",
    "anime": "Anime",
    "general": "General",
}

# Categoría de CR → tema (CR la usa para el tema de la campaña, no para el tipo).
_CATEGORY = {
    "gaming": "gaming", "games": "gaming", "gta": "gaming", "esports": "gaming",
    "music": "music", "musica": "music",
    "sports": "sports", "sport": "sports", "fitness": "sports",
    "movies": "film", "film": "film", "tv": "film", "entertainment": "film",
    "business": "business", "finance": "business", "crypto": "business", "real estate": "business",
    "technology": "tech", "tech": "tech", "ai": "tech",
    "anime": "anime",
    "podcast": "streamers", "podcasts": "streamers", "irl": "streamers", "streamer": "streamers",
    "comedy": "streamers", "lifestyle": "streamers",
}

# Orden = prioridad (anime antes que gaming/cine; música antes que streamers...).
_TEXT: list[tuple[str, str]] = [
    ("anime", r"\banime\b|\bmanga\b|crunchyroll|one piece|naruto|demon slayer"),
    ("music", r"\bmusic\b|\bsong\b|\balbum\b|\bconcert\b|live performance|\bsinger\b|\bband\b|\brapper\b|"
              r"\bdj\b|lyrical lemonade|official sound|m[uú]sica|canci[oó]n"),
    ("gaming", r"\bgaming\b|\bgameplay\b|\bgame\b|\bgta\b|valorant|overwatch|fortnite|minecraft|roblox|"
               r"\bsega\b|blizzard|\bsteam\b|playstation|xbox|nintendo|\besports?\b|videojuego"),
    ("sports", r"\bsports?\b|\bnba\b|\bnfl\b|\bufc\b|\bmma\b|boxing|bare knuckle|\bko(?:s)?\b|soccer|football|"
               r"pickleball|basketball|tennis|\bgolf\b|f[uú]tbol|deporte"),
    ("film", r"\bmovie\b|\bfilm\b|trailer|\bseries\b|netflix|\bhbo\b|\bdisney\b|marvel(?! contest)|"
             r"pel[ií]cula|\bserie\b|\btv show\b"),
    ("tech", r"\btech\b|technology|\bai\b|\bapp\b|software|\bphone\b|galaxy|iphone|samsung|gadget|tecnolog"),
    ("business", r"\bbusiness\b|entrepreneur|\bfinance\b|investing|\btrading\b|\bcrypto\b|real estate|"
                 r"\bmoney\b|\bceo\b|\bnyse\b|\bsales\b|negocio|finanzas|inversi"),
    ("streamers", r"\bpodcast\b|\bstreamer\b|\bstream\b|\birl\b|\bkick\b|\btwitch\b|comedian|stand-?up|"
                  r"interview|\bvlog\b|ishowspeed|influencer|creator clips|directos?"),
]


def campaign_topic(name: str, category: str | None = None, brief: str = "") -> str:
    """Tema de una campaña: primero el nombre, luego la categoría de CR, luego el brief."""
    for text in (name or "",):
        for topic, pat in _TEXT:
            if re.search(pat, text, re.I):
                return topic
    cat = (category or "").strip().lower()
    if cat in _CATEGORY:
        return _CATEGORY[cat]
    for topic, pat in _TEXT:
        if re.search(pat, (brief or "")[:4000], re.I):
            return topic
    return "general"


def account_accepts(account_topic: str | None, campaign_topic_: str | None, assigned: set[str]) -> bool:
    """Una cuenta sin tema acepta todo (compatibilidad). Con tema, solo su tema; las cuentas
    "general" reciben además los temas que no tienen ninguna cuenta asignada."""
    if not account_topic:
        return True
    ct = campaign_topic_ or "general"
    if account_topic == ct:
        return True
    return account_topic == "general" and ct not in assigned
