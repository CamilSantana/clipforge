"""Clave maestra del motor.

En Windows la clave maestra (256 bits aleatorios) se guarda protegida con DPAPI,
atada al usuario de Windows: copiar el archivo a otra PC no sirve para leerla.
Fuera de Windows (desarrollo y pruebas) se usa un archivo con permisos 0600 y
se marca como no apto para producción.
"""

from __future__ import annotations

import ctypes
import os
import secrets
import sys
from pathlib import Path

KEY_BYTES = 32
_ENTROPY = b"ClipForge master key v1"


class KeyError_(RuntimeError):
    pass


if sys.platform == "win32":  # pragma: no cover - solo en Windows
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(data: bytes) -> _DataBlob:
        buf = ctypes.create_string_buffer(data, len(data))
        return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    def _dpapi(data: bytes, protect: bool) -> bytes:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        src, ent, out = _blob(data), _blob(_ENTROPY), _DataBlob()
        CRYPTPROTECT_UI_FORBIDDEN = 0x1
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        ok = fn(ctypes.byref(src), None, ctypes.byref(ent), None, None,
                CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
        if not ok:
            raise KeyError_("DPAPI no pudo procesar la clave maestra")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            kernel32.LocalFree(out.pbData)


def is_production_grade() -> bool:
    return sys.platform == "win32"


def load_or_create_master_key(keys_dir: Path) -> bytes:
    keys_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":  # pragma: no cover
        path = keys_dir / "master.key.dpapi"
        if path.exists():
            key = _dpapi(path.read_bytes(), protect=False)
        else:
            key = secrets.token_bytes(KEY_BYTES)
            _write_new(path, _dpapi(key, protect=True))
    else:
        path = keys_dir / "master.key.dev"
        if path.exists():
            key = path.read_bytes()
        else:
            key = secrets.token_bytes(KEY_BYTES)
            _write_new(path, key)
    if len(key) != KEY_BYTES:
        raise KeyError_("La clave maestra está dañada")
    return key


def _write_new(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
