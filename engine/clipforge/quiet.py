"""Windows: que ningún programa hijo (ffmpeg, ffprobe, yt-dlp, deno...) abra una consola.

ClipForge corre con pythonw (sin consola). En ese caso Windows crea una ventana de
terminal nueva para cada programa de consola que se lanza, y se ve parpadear en
pantalla. Aquí se añade CREATE_NO_WINDOW por defecto a todo subprocess.Popen.
"""

from __future__ import annotations

import subprocess
import sys

_installed = False


def hide_child_consoles() -> bool:
    """Instala el parche una sola vez. Devuelve True si se aplicó (solo Windows)."""
    global _installed
    if _installed or sys.platform != "win32":
        return False
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    original_init = subprocess.Popen.__init__

    def __init__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        flags = kwargs.get("creationflags") or 0
        # Si alguien pide consola nueva o separada a propósito, se respeta.
        if not flags & (getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10) | getattr(subprocess, "DETACHED_PROCESS", 0x8)):
            kwargs["creationflags"] = flags | flag
        original_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = __init__  # type: ignore[method-assign]
    _installed = True
    return True
