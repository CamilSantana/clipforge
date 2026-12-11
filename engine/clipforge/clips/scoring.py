"""Fórmula viral: busca los mejores momentos y los recorta en frases completas.

Puntaje = 100 · sigmoide(0.30·Público + 0.20·Gancho + 0.20·Texto + 0.20·Audio + 0.10·Visual − castigos)

Si no hay señal de público (chat, mapa de calor de clips), su peso se reparte entre
las demás. Cada componente usa z-scores relativos al propio video.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .signals import Signals
from .transcribe import Segment, Transcript

WEIGHTS = {"publico": 0.30, "gancho": 0.20, "texto": 0.20, "audio": 0.20, "visual": 0.10}


@dataclass
class Candidate:
    start: float
    end: float
    score: float
    detail: dict[str, float]
    text: str
    hook: dict | None = None
    keep: list[tuple[float, float]] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self.end - self.start


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _mean(a: np.ndarray, lo: int, hi: int) -> float:
    part = a[max(lo, 0):max(hi, lo + 1)]
    return float(part.mean()) if part.size else 0.0


def score_window(sig: Signals, start: float, end: float, words_per_sec: float,
                 audience: np.ndarray | None, ends_clean: bool,
                 learned: dict[str, float] | None = None) -> tuple[float, dict[str, float]]:
    lo, hi = int(start), int(math.ceil(end))
    hook_hi = min(lo + 3, hi)
    audio_slice = sig.audio[lo:hi]
    top = np.sort(audio_slice)[-max(1, len(audio_slice) // 3):] if audio_slice.size else np.zeros(1)
    parts = {
        "gancho": 2.0 * _mean(sig.text, lo, hook_hi) + 0.6 * _mean(sig.audio_peak, lo, hook_hi)
        + 0.4 * _mean(sig.speech, lo, hook_hi),
        "texto": 1.5 * _mean(sig.text, lo, hi) + 0.5 * _mean(sig.speech, lo, hi),
        "audio": float(top.mean()) + 0.3 * float(np.max(sig.audio_peak[lo:hi], initial=0)),
        "visual": _mean(sig.visual, lo, hi),
    }
    weights = dict(WEIGHTS)
    if learned:  # pesos aprendidos con tus resultados reales (fase 5)
        weights.update({k: v for k, v in learned.items() if k in weights})
    if audience is not None and audience.size:
        parts["publico"] = _mean(audience, lo, hi)
    else:
        extra = weights.pop("publico") / len(weights)
        weights = {k: v + extra for k, v in weights.items()}
    penalties = 2.0 * _mean(sig.silence, lo, hi)
    if words_per_sec < 1.2:
        penalties += 0.6  # poca conversación: suele aburrir en vertical
    if not ends_clean:
        penalties += 0.5
    raw = sum(weights[k] * parts[k] for k in weights) - penalties
    detail = {k: round(v, 3) for k, v in parts.items()}
    detail["castigos"] = round(penalties, 3)
    return 100 * sigmoid(raw), detail


def _ends_sentence(seg: Segment) -> bool:
    return seg.text.rstrip().endswith((".", "!", "?", "…", '"'))


def find_hook(sig: Signals, tr: Transcript, start: float, end: float) -> dict | None:
    """Gancho adelantado: la mejor frase corta del clip, si no está ya al principio."""
    best, best_val = None, 0.0
    for seg in tr.segments:
        if seg.start < start + 5 or seg.end > end or not 1.5 <= seg.end - seg.start <= 4.5:
            continue
        lo, hi = int(seg.start), int(math.ceil(seg.end))
        val = 2 * _mean(sig.text, lo, hi) + _mean(sig.audio_peak, lo, hi) + 0.5 * _mean(sig.audio, lo, hi)
        if val > best_val:
            best, best_val = seg, val
    if best is None or best_val < 1.0:
        return None
    return {"start": best.start, "end": best.end, "text": best.text, "value": round(best_val, 3)}


def tighten(tr: Transcript, start: float, end: float, max_gap: float = 0.6, pad: float = 0.15) -> list[tuple[float, float]]:
    """Ritmo: tramos a conservar quitando silencios largos entre palabras."""
    words = [w for w in tr.words if w.start >= start - 0.05 and w.end <= end + 0.05]
    if not words:
        return [(start, end)]
    keep: list[list[float]] = [[max(start, words[0].start - pad), words[0].end + pad]]
    for w in words[1:]:
        if w.start - keep[-1][1] > max_gap:
            keep.append([w.start - pad, w.end + pad])
        else:
            keep[-1][1] = w.end + pad
    keep[-1][1] = min(end, keep[-1][1])
    return [(round(a, 3), round(b, 3)) for a, b in keep if b - a > 0.2]


def find_candidates(sig: Signals, tr: Transcript, *, min_len: float = 20, max_len: float = 60,
                    max_clips: int = 8, audience: np.ndarray | None = None,
                    learned: dict[str, float] | None = None) -> list[Candidate]:
    segs = [s for s in tr.segments if s.end > s.start]
    found: list[Candidate] = []
    for i, first in enumerate(segs):
        words = 0
        for j in range(i, len(segs)):
            last = segs[j]
            words += max(len(last.words), len(last.text.split()))
            length = last.end - first.start
            if length > max_len:
                break
            if length < min_len:
                continue
            val, detail = score_window(sig, first.start, last.end, words / max(length, 1),
                                       audience, _ends_sentence(last), learned)
            text = " ".join(s.text for s in segs[i:j + 1])
            found.append(Candidate(first.start, last.end, round(val, 2), detail, text))
    found.sort(key=lambda c: c.score, reverse=True)
    chosen: list[Candidate] = []
    for cand in found:
        if all(cand.end <= c.start or cand.start >= c.end for c in chosen):
            cand.hook = find_hook(sig, tr, cand.start, cand.end)
            cand.keep = tighten(tr, cand.start, cand.end)
            chosen.append(cand)
        if len(chosen) >= max_clips:
            break
    return chosen


def music_candidates(sig: Signals, duration: float, *, min_len: float = 8, max_len: float = 45,
                     max_clips: int = 3) -> list[Candidate]:
    """Modo música/actuación en vivo (sin voz que recortar): ventanas elegidas por energía del sonido,
    picos y cambios de imagen. Un video corto se usa casi entero."""
    if duration < min_len:
        return []
    if duration <= max_len + 3:
        end = min(duration, max_len)
        return [Candidate(0.0, round(end, 2), 60.0, {"modo": 1.0}, "", None, [(0.0, round(end, 2))])]
    length = max(min_len, min(max_len, 30.0))
    found = []
    t = 0.0
    while t + length <= duration:
        lo, hi = int(t), int(math.ceil(t + length))
        val = (float(np.mean(sig.audio[lo:hi])) if sig.audio[lo:hi].size else 0.0) \
            + 0.8 * _mean(sig.audio_peak, lo, min(lo + 3, hi)) + 0.4 * _mean(sig.visual, lo, hi) \
            - 2.0 * _mean(sig.silence, lo, hi)
        found.append(Candidate(round(t, 2), round(t + length, 2), round(60 + 10 * val, 2), {"modo": 1.0}, ""))
        t += 2.0
    found.sort(key=lambda c: c.score, reverse=True)
    chosen: list[Candidate] = []
    for c in found:
        if all(c.end <= o.start or c.start >= o.end for o in chosen):
            c.keep = [(c.start, c.end)]
            chosen.append(c)
        if len(chosen) >= max_clips:
            break
    return chosen


def screen_text_lines(brief: str, limit: int = 12) -> list[str]:
    """Frases de ejemplo para el texto en pantalla que da el propio brief ("EXAMPLE LINES",
    "on screen text"...). La campaña dice usarlas o escribir otras parecidas."""
    import re
    low = brief or ""
    m = (re.search(r"example lines|text bank|frases de ejemplo", low, re.I)
         or re.search(r"on[- ]screen text\s+required|texto en pantalla", low, re.I))
    if not m:
        return []
    instr = re.compile(r"\b(?:bank|write your own|post|submit|views|every clip|use these|lowercase|caption|"
                       r"hashtag|download|approved folder|must|required|don.t|do not|keep the)\b", re.I)
    out: list[str] = []
    for raw in low[m.end():m.end() + 4000].splitlines():
        line = raw.strip(" \t•-·")
        if not line:
            continue
        if line.isupper() and len(line) > 3 and out:  # siguiente sección (CAPTIONS & TAGGING...)
            break
        if 15 <= len(line) <= 90 and not line.isupper() and not re.search(r"https?://|#\w", line) \
                and not instr.search(line) and not re.match(r"(?i)(angle|\d+\s*[.·)])", line) \
                and len(line.split()) >= 5:  # los títulos de ángulo ("Even better live") no son frases
            out.append(line[0].lower() + line[1:] if line[:2] != line[:2].upper() else line)
        if len(out) >= limit:
            break
    return out


def heuristic_title(text: str, limit: int = 90) -> str:
    """Título de respaldo si no hay IA local: la primera frase con gancho."""
    sentences = [s.strip() for s in text.replace("!", "!|").replace("?", "?|").replace(".", ".|").split("|")]
    sentences = [s for s in sentences if len(s) > 12] or [text.strip()]
    best = max(sentences[:4], key=lambda s: ("?" in s) * 2 + ("!" in s) + min(len(s), 70) / 70)
    best = best.strip(" .")
    return (best[: limit - 1] + "…") if len(best) > limit else best
