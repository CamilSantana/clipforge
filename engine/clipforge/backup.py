"""Respaldo cifrado del "cerebro" (base de datos con cuentas, métricas y aprendizaje).

1. Copia consistente de SQLite con la API de backup (sirve con la app funcionando).
2. Comprime y cifra con AES-256-GCM usando una clave de respaldo propia.
3. Guarda el archivo en data/backups y conserva los últimos N.
La subida a Cloudflare R2 se añade cuando exista la cuenta; el archivo ya sale cifrado
de Fenrir, así que R2 nunca ve nada en claro.

La clave de respaldo NO es la clave maestra atada a Windows: si Fenrir se formatea,
con la clave de respaldo (que limo guarda en Bóveda) se puede restaurar.
"""

from __future__ import annotations

import gzip
import secrets
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"CFBK1"
KEEP = 14


def new_backup_key() -> str:
    return secrets.token_hex(32)


def _aead(key_hex: str) -> AESGCM:
    key = bytes.fromhex(key_hex)
    if len(key) != 32:
        raise ValueError("La clave de respaldo debe tener 64 caracteres hexadecimales")
    return AESGCM(key)


def create_backup(db_path: Path, out_dir: Path, key_hex: str, keep: int = KEEP) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "snap.db"
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        raw = gzip.compress(snap.read_bytes(), compresslevel=6)
    nonce = secrets.token_bytes(12)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    blob = MAGIC + nonce + _aead(key_hex).encrypt(nonce, raw, MAGIC + stamp.encode())
    target = out_dir / f"clipforge-{stamp}.cfbk"
    target.write_bytes(stamp.encode() + b"\n" + blob)
    for old in sorted(out_dir.glob("clipforge-*.cfbk"))[:-keep]:
        old.unlink()
    return target


def restore_backup(backup: Path, key_hex: str, db_target: Path) -> None:
    data = backup.read_bytes()
    stamp, _, blob = data.partition(b"\n")
    if not blob.startswith(MAGIC):
        raise ValueError("No es un respaldo de ClipForge")
    nonce, ct = blob[len(MAGIC):len(MAGIC) + 12], blob[len(MAGIC) + 12:]
    raw = gzip.decompress(_aead(key_hex).decrypt(nonce, ct, MAGIC + stamp))
    if db_target.exists():
        raise FileExistsError("Ya hay una base de datos; muévela antes de restaurar")
    db_target.write_bytes(raw)
