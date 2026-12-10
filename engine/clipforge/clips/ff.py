"""Llamadas a FFmpeg/ffprobe. Siempre con lista de argumentos, nunca con shell."""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
from pathlib import Path


class FFError(RuntimeError):
    pass


def exe(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise FFError(f"No se encontró {name}; instala FFmpeg")
    return path


def run(args: list[str], *, timeout: float = 3600, cwd: Path | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                          check=False, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-6:])
        raise FFError(f"{Path(args[0]).stem} falló: {tail}")
    return proc


def ffmpeg(*args: str, timeout: float = 3600, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return run([exe("ffmpeg"), "-hide_banner", "-nostdin", *args], timeout=timeout, cwd=cwd)


def probe_json(path: Path) -> dict:
    out = run([exe("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
              timeout=120)
    return json.loads(out.stdout or "{}")


def duration(path: Path) -> float:
    data = probe_json(path)
    try:
        return float(data["format"]["duration"])
    except (KeyError, ValueError) as exc:
        raise FFError("No se pudo leer la duración del video") from exc


@functools.cache
def has_nvenc() -> bool:
    """True si FFmpeg puede codificar con la GPU NVIDIA (h264_nvenc)."""
    try:
        ffmpeg("-f", "lavfi", "-i", "color=black:s=256x256:d=0.1", "-c:v", "h264_nvenc",
               "-f", "null", "-", timeout=30)
        return True
    except (FFError, subprocess.TimeoutExpired):
        return False


def pcm_mono(path: Path, rate: int = 16000, timeout: float = 1800) -> bytes:
    """Audio del video en PCM 16 bits mono (para medir energía)."""
    proc = subprocess.run([exe("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-i", str(path),
                           "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
                          capture_output=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise FFError("No se pudo leer el audio del video")
    return proc.stdout
