"""Tokens de dispositivo para la API local.

Cada dispositivo (la ventana de escritorio, el móvil) recibe su propio token
aleatorio. En la base de datos solo se guarda su hash SHA-256, así que robar la
base no da acceso. Un dispositivo se puede revocar sin tocar los demás.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

TOKEN_BYTES = 32


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_match(token: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token), expected_hash)


def write_local_token(path: Path, token: str) -> None:
    """Deja el token de la app de escritorio en un archivo solo legible por el usuario."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token)
    os.replace(tmp, path)
