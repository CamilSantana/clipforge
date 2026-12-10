"""Transcripción con Whisper (faster-whisper) y marcas de tiempo por palabra.

En Fenrir corre en la GPU (RTX 5060, int8_float16, ~3 GB). Si CUDA falla, cae a CPU
con int8, más lento pero funciona. La transcripción se guarda en JSON junto al
video para no repetirla.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

log = logging.getLogger("clipforge.whisper")


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float = 1.0


@dataclass
class Segment:
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)


@dataclass
class Transcript:
    language: str
    duration: float
    segments: list[Segment]

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> Transcript:
        data = json.loads(raw)
        segs = [Segment(s["start"], s["end"], s["text"], [Word(**w) for w in s.get("words", [])])
                for s in data["segments"]]
        return cls(data["language"], data["duration"], segs)

    @property
    def words(self) -> list[Word]:
        return [w for s in self.segments for w in s.words]


class Transcriber(Protocol):
    def transcribe(self, audio_path: Path, language: str | None = None) -> Transcript: ...


def _add_nvidia_dlls() -> None:
    """En Windows, las DLL de CUDA instaladas por pip (nvidia-cublas/cudnn) no están en el PATH."""
    if sys.platform != "win32":
        return
    import site
    for base in site.getsitepackages():
        root = Path(base) / "nvidia"
        if root.is_dir():
            for bin_dir in root.glob("*/bin"):
                os.add_dll_directory(str(bin_dir))
                os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"


class WhisperTranscriber:
    """Carga el modelo una sola vez y lo libera tras un rato sin uso (la GPU es compartida)."""

    def __init__(self, model_name: str, models_dir: Path) -> None:
        self.model_name = model_name
        self.models_dir = models_dir
        self._model = None
        self._lock = threading.Lock()
        self.device = "?"

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover - depende de la instalación
            raise RuntimeError("Falta faster-whisper: pip install faster-whisper") from exc
        _add_nvidia_dlls()
        root = str(self.models_dir / "whisper")
        try:
            self._model = WhisperModel(self.model_name, device="cuda", compute_type="int8_float16",
                                       download_root=root)
            self.device = "cuda"
        except Exception as exc:  # noqa: BLE001 - sin GPU se sigue en CPU
            log.warning("Whisper en GPU no disponible (%s); uso CPU", exc)
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8",
                                       download_root=root)
            self.device = "cpu"
        return self._model

    def unload(self) -> None:
        with self._lock:
            self._model = None

    def transcribe(self, audio_path: Path, language: str | None = None) -> Transcript:
        with self._lock:
            model = self._load()
            # faster-whisper 1.2.1 falla con PyAV 19 ("metadata_errors"): decodificamos con
            # ffmpeg a float32 16 kHz y le pasamos el array.
            import numpy as np

            from .ff import pcm_mono
            audio = np.frombuffer(pcm_mono(audio_path, 16000), dtype=np.int16).astype(np.float32) / 32768.0
            segments, info = model.transcribe(
                audio, language=language, word_timestamps=True, vad_filter=True,
                beam_size=5, condition_on_previous_text=False)
            out: list[Segment] = []
            for seg in segments:
                words = [Word(round(w.start, 3), round(w.end, 3), w.word.strip(), round(w.probability, 3))
                         for w in (seg.words or []) if w.word.strip()]
                out.append(Segment(round(seg.start, 3), round(seg.end, 3), seg.text.strip(), words))
            return Transcript(info.language, round(info.duration, 3), out)


def cached_transcribe(transcriber: Transcriber, video: Path, language: str | None) -> Transcript:
    cache = video.with_suffix(".transcript.json")
    if cache.is_file():
        return Transcript.from_json(cache.read_text(encoding="utf-8"))
    result = transcriber.transcribe(video, language)
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(result.to_json(), encoding="utf-8")
    tmp.replace(cache)
    return result
