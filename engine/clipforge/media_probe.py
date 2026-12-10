"""Lectura de las características de un video con ffprobe (sin decodificarlo)."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class ProbeError(RuntimeError):
    pass


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    duration: float
    size_bytes: int

    @property
    def vertical_or_square(self) -> bool:
        return self.height >= self.width


def probe(path: Path) -> VideoInfo:
    exe = shutil.which("ffprobe")
    if exe is None:
        raise ProbeError("No se encontró ffprobe; instala FFmpeg")
    cmd = [exe, "-v", "error", "-select_streams", "v:0", "-show_entries",
           "stream=width,height:format=duration,size", "-of", "json", str(path)]
    # Lista de argumentos, sin shell: el nombre del archivo nunca se interpreta.
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if out.returncode != 0:
        raise ProbeError("El archivo no es un video válido")
    data = json.loads(out.stdout or "{}")
    try:
        stream = data["streams"][0]
        return VideoInfo(int(stream["width"]), int(stream["height"]),
                         float(data["format"]["duration"]), int(data["format"]["size"]))
    except (KeyError, IndexError, ValueError) as exc:
        raise ProbeError("No se pudieron leer las medidas del video") from exc


def check_for_format(info: VideoInfo, fmt: str) -> list[str]:
    """Reglas mínimas de la fase 1; el inspector completo llega en la fase 2."""
    problems = []
    if fmt == "short":
        if not info.vertical_or_square:
            problems.append("Un Short debe ser vertical o cuadrado")
        if info.duration > 180:
            problems.append("Un Short dura como máximo 3 minutos")
    if fmt == "reel":
        if not 3 <= info.duration <= 900:
            problems.append("Un Reel por API dura entre 3 segundos y 15 minutos")
        if info.size_bytes > 300 * 1024 * 1024:
            problems.append("Un Reel por API pesa como máximo 300 MB")
    return problems
