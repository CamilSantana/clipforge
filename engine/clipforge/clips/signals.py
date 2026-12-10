"""Señales por segundo de un video: audio, imagen y texto.

Todas se normalizan con z-score respecto al propio video, así un streamer que grita
siempre no gana solo por volumen: cuenta lo que se sale de SU normalidad.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import ff
from .transcribe import Transcript

RATE = 16000

# Palabras y patrones que suelen marcar un momento con gancho (ES + EN).
HOOK_PATTERNS = [
    r"\bno puede ser\b", r"\bqu[eé] (fue|pas[oó]) eso\b", r"\bmira(d)?\b", r"\bincre[ií]ble\b",
    r"\bnunca\b", r"\bjam[aá]s\b", r"\bsecreto\b", r"\bnadie\b", r"\bpor qu[eé]\b", r"\bla verdad\b",
    r"\bwhat\b", r"\bno way\b", r"\bbro\b", r"\bnever\b", r"\bsecret\b", r"\bwhy\b", r"\bthe truth\b",
    r"\bliterally\b", r"\binsane\b", r"\bwait\b", r"\bespera\b", r"\bya\b!", r"\bwow\b",
]
LAUGH_PATTERNS = [r"\b(ja){2,}\b", r"\b(je){2,}\b", r"\b(ha){2,}\b", r"\blol\b", r"\bxd\b", r"\blmao\b"]
_HOOK = re.compile("|".join(HOOK_PATTERNS), re.IGNORECASE)
_LAUGH = re.compile("|".join(LAUGH_PATTERNS), re.IGNORECASE)


@dataclass
class Signals:
    """Una fila por segundo."""

    seconds: int
    audio: np.ndarray       # energía (z)
    audio_peak: np.ndarray  # picos súbitos de volumen (z)
    visual: np.ndarray      # cambios de escena (z)
    speech: np.ndarray      # palabras por segundo (z)
    text: np.ndarray        # gancho en el texto (0..1 aprox.)
    silence: np.ndarray     # 1 si el segundo es casi silencio


def zscore(values: np.ndarray) -> np.ndarray:
    values = values.astype(float)
    std = values.std()
    if std < 1e-9:
        return np.zeros_like(values)
    return np.clip((values - values.mean()) / std, -4, 4)


def audio_energy(pcm: bytes, seconds: int) -> tuple[np.ndarray, np.ndarray]:
    """Devuelve (rms en dB por segundo, máscara de silencio)."""
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    need = seconds * RATE
    if samples.size < need:
        samples = np.pad(samples, (0, need - samples.size))
    frames = samples[:need].reshape(seconds, RATE)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    return db, (db < -45).astype(float)


def scene_changes(video: Path, seconds: int) -> np.ndarray:
    """Número de cortes de escena por segundo (filtro scdet de FFmpeg, a baja resolución)."""
    counts = np.zeros(seconds)
    try:
        proc = ff.ffmpeg("-i", str(video), "-an", "-vf", "scale=320:-2,scdet=threshold=12",
                         "-f", "null", "-", timeout=3600)
    except ff.FFError:
        return counts
    for match in re.finditer(r"lavfi\.scd\.time:\s*([0-9.]+)", proc.stderr):
        sec = int(float(match.group(1)))
        if 0 <= sec < seconds:
            counts[sec] += 1
    return counts


def text_signals(tr: Transcript, seconds: int) -> tuple[np.ndarray, np.ndarray]:
    speech = np.zeros(seconds)
    hook = np.zeros(seconds)
    for w in tr.words:
        sec = min(int(w.start), seconds - 1)
        if sec >= 0:
            speech[sec] += 1
    for seg in tr.segments:
        hits = len(_HOOK.findall(seg.text)) + 2 * len(_LAUGH.findall(seg.text))
        hits += seg.text.count("?") * 0.5 + seg.text.count("!") * 0.5
        if hits:
            lo, hi = int(seg.start), max(int(seg.start) + 1, int(np.ceil(seg.end)))
            hook[lo:min(hi, seconds)] += hits
    return speech, hook


def compute(video: Path, tr: Transcript, pcm: bytes | None = None) -> Signals:
    seconds = max(1, int(np.ceil(tr.duration)))
    pcm = pcm if pcm is not None else ff.pcm_mono(video, RATE)
    db, silence = audio_energy(pcm, seconds)
    peak = np.maximum(0, np.diff(db, prepend=db[0]))
    speech, hook = text_signals(tr, seconds)
    return Signals(
        seconds=seconds,
        audio=zscore(db),
        audio_peak=zscore(peak),
        visual=zscore(scene_changes(video, seconds)),
        speech=zscore(speech),
        text=np.clip(hook / 3.0, 0, 1),
        silence=silence,
    )
