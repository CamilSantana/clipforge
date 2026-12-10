import asyncio
import json
import sqlite3

import httpx
import pytest
from cryptography.exceptions import InvalidTag

from clipforge.backup import create_backup, new_backup_key, restore_backup
from clipforge.notify import Notifier


def test_backup_roundtrip_is_encrypted(tmp_path):
    db = tmp_path / "a.db"
    con = sqlite3.connect(db)
    con.execute("create table t(x)")
    con.execute("insert into t values ('dato-secreto')")
    con.commit()
    con.close()
    key = new_backup_key()
    bk = create_backup(db, tmp_path / "bk", key)
    assert b"dato-secreto" not in bk.read_bytes()
    restore_backup(bk, key, tmp_path / "r.db")
    assert sqlite3.connect(tmp_path / "r.db").execute("select x from t").fetchone()[0] == "dato-secreto"
    with pytest.raises(InvalidTag):
        restore_backup(bk, new_backup_key(), tmp_path / "r2.db")


def test_backup_rotation_keeps_last(tmp_path):
    db = tmp_path / "a.db"
    sqlite3.connect(db).close()
    key = new_backup_key()
    import time
    for _ in range(3):
        create_backup(db, tmp_path / "bk", key, keep=2)
        time.sleep(1.05)
    assert len(list((tmp_path / "bk").glob("*.cfbk"))) == 2


def test_telegram_sends_only_to_configured_chat(state):
    sent = []

    def tg(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    n = Notifier(state, httpx.AsyncClient(transport=httpx.MockTransport(tg)))
    assert asyncio.run(n.send("hola")) is False  # sin configurar, no envía
    n.configure("123:ABC", "987654")
    assert asyncio.run(n.send("Clip publicado")) is True
    assert sent == [{"chat_id": "987654", "text": "Clip publicado", "disable_web_page_preview": True}]
    with pytest.raises(ValueError):
        n.configure("123:ABC", "@canal")
