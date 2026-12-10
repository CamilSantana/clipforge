"""Cifrado de secretos (tokens de YouTube, Instagram, Clipeamos, Telegram).

AES-256-GCM con nonce aleatorio de 96 bits por mensaje. El contexto (por ejemplo
"account:3:youtube_refresh") va como datos asociados: un secreto copiado a otra
fila de la base de datos no se puede descifrar.
"""

from __future__ import annotations

import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION = b"\x01"
_NONCE = 12


class VaultError(RuntimeError):
    pass


class Vault:
    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise VaultError("Se necesita una clave de 256 bits")
        self._aead = AESGCM(key)

    def seal(self, plaintext: str, context: str) -> bytes:
        if not context:
            raise VaultError("Falta el contexto del secreto")
        nonce = secrets.token_bytes(_NONCE)
        ct = self._aead.encrypt(nonce, plaintext.encode("utf-8"), _aad(context))
        return _VERSION + nonce + ct

    def open(self, blob: bytes, context: str) -> str:
        if len(blob) < 1 + _NONCE + 16 or blob[:1] != _VERSION:
            raise VaultError("Secreto con formato desconocido")
        nonce, ct = blob[1 : 1 + _NONCE], blob[1 + _NONCE :]
        try:
            return self._aead.decrypt(nonce, ct, _aad(context)).decode("utf-8")
        except InvalidTag as exc:
            raise VaultError("Secreto alterado o de otro contexto") from exc


def _aad(context: str) -> bytes:
    return b"clipforge:" + context.encode("utf-8")
