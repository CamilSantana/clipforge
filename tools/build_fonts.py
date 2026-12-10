"""Genera las fuentes ClipForge Sans/Emoji (OFL) desde Google Fonts.

Uso: python tools/build_fonts.py   (necesita fonttools e internet)
Montserrat variable → instancia wght 800 · Noto Emoji variable → wght 600,
renombradas para que libass las encuentre por nombre fijo.
"""
from __future__ import annotations

import io
import sys
import urllib.request
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

BASE = "https://github.com/google/fonts/raw/main/ofl/"
FONTS = [
    ("montserrat/Montserrat%5Bwght%5D.ttf", 800, "ClipForge Sans", "ClipForgeSans"),
    ("notoemoji/NotoEmoji%5Bwght%5D.ttf", 600, "ClipForge Emoji", "ClipForgeEmoji"),
]
OUT = Path(__file__).resolve().parents[1] / "engine" / "clipforge" / "clips" / "fonts"


def build(src: str, weight: int, family: str, ps: str) -> Path:
    with urllib.request.urlopen(BASE + src, timeout=120) as resp:  # noqa: S310 - URL fija https
        data = resp.read()
    font = instancer.instantiateVariableFont(TTFont(io.BytesIO(data)), {"wght": weight})
    name = font["name"]
    for rec in list(name.names):
        if rec.nameID in (1, 2, 3, 4, 6, 16, 17):
            name.removeNames(nameID=rec.nameID)
    for nid, val in ((1, family), (2, "Regular"), (3, f"{ps};1.0"), (4, family), (6, ps)):
        name.setName(val, nid, 3, 1, 0x409)
        name.setName(val, nid, 1, 0, 0)
    font["OS/2"].usWeightClass = weight
    out = OUT / f"{ps}.ttf"
    font.save(out)
    return out


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for args in FONTS:
        print("ok", build(*args))
    sys.exit(0)
