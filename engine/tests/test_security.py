import sys

import pytest

from clipforge.config import Settings
from clipforge.security.keys import load_or_create_master_key
from clipforge.security.session import hash_token, new_token, tokens_match
from clipforge.security.vault import Vault, VaultError


def test_vault_roundtrip_and_context_binding(tmp_path):
    vault = Vault(load_or_create_master_key(tmp_path))
    blob = vault.seal("refresh-123", "account:1:refresh_token")
    assert b"refresh-123" not in blob
    assert vault.open(blob, "account:1:refresh_token") == "refresh-123"
    with pytest.raises(VaultError):
        vault.open(blob, "account:2:refresh_token")


def test_vault_detects_tampering(tmp_path):
    vault = Vault(load_or_create_master_key(tmp_path))
    blob = bytearray(vault.seal("x", "c"))
    blob[-1] ^= 1
    with pytest.raises(VaultError):
        vault.open(bytes(blob), "c")


def test_master_key_is_stable_and_private(tmp_path):
    k1 = load_or_create_master_key(tmp_path)
    k2 = load_or_create_master_key(tmp_path)
    assert k1 == k2 and len(k1) == 32
    key_file = next(tmp_path.iterdir())
    if sys.platform == "win32":
        assert k1 not in key_file.read_bytes()  # DPAPI: nunca en claro
    else:
        assert key_file.stat().st_mode & 0o077 == 0


def test_tokens_are_hashed_and_compared_safely():
    token = new_token()
    assert len(token) >= 40
    assert tokens_match(token, hash_token(token))
    assert not tokens_match(token + "x", hash_token(token))


def test_settings_refuse_non_loopback_host(tmp_path):
    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, host="0.0.0.0")
