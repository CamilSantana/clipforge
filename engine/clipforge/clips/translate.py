"""Versión en inglés de un clip: subtítulos traducidos con la IA local.

La voz original se mantiene (nunca se clona la voz de nadie). Los tiempos de cada
frase se conservan y las palabras traducidas se reparten dentro de la frase.
"""

from __future__ import annotations

from .transcribe import Segment, Transcript, Word


def segments_in(tr: Transcript, start: float, end: float, hook: dict | None) -> list[Segment]:
    spans = [(start, end)] + ([(hook["start"], hook["end"])] if hook else [])
    return [s for s in tr.segments if any(s.end > a and s.start < b for a, b in spans)]


def retime(seg: Segment, text: str) -> Segment:
    words = text.split()
    if not words:
        return Segment(seg.start, seg.end, text, [])
    span = max(seg.end - seg.start, 0.3)
    weights = [max(len(w), 2) for w in words]
    total = sum(weights)
    t, out = seg.start, []
    for w, k in zip(words, weights):
        d = span * k / total
        out.append(Word(round(t, 3), round(t + d * 0.92, 3), w))
        t += d
    return Segment(seg.start, seg.end, text, out)


def build_translated(tr: Transcript, segs: list[Segment], texts: list[str], target: str) -> Transcript:
    replaced = {id(s): retime(s, t) for s, t in zip(segs, texts)}
    out = [replaced.get(id(s), s) for s in tr.segments if id(s) in replaced]
    return Transcript(target, tr.duration, out)
