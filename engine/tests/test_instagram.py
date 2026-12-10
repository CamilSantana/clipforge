from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import httpx

from clipforge.publishers import instagram
from clipforge.publishers.r2 import presign
from clipforge.publishing import make_publish_handler
from clipforge.storage.models import Account, Publication
from clipforge.storage.secrets_repo import put_secret


def test_sigv4_presign_matches_aws_example():
    # Ejemplo oficial de AWS (URL prefirmada GET, us-east-1).
    url = presign("GET", "examplebucket.s3.amazonaws.com", "/test.txt", "AKIAIOSFODNN7EXAMPLE",
                  "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", region="us-east-1", expires=86400,
                  now=datetime(2013, 5, 24, tzinfo=UTC))
    assert url.endswith("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")


def test_publish_reel_flow():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path.endswith("/media") and req.method == "POST":
            assert b"REELS" in req.content
            return httpx.Response(200, json={"id": "C1"})
        if req.url.path.endswith("/C1"):
            return httpx.Response(200, json={"status_code": "FINISHED"})
        if req.url.path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "M1"})
        return httpx.Response(200, json={"permalink": "https://instagram.com/reel/x"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = asyncio.run(instagram.publish_reel(http, "IG1", "TOK", "https://r2/x.mp4", "hola", poll_seconds=0))
    assert out == {"id": "M1", "url": "https://instagram.com/reel/x"}


def test_publish_handler_instagram_uses_r2_and_cleans_up(state, tmp_path):
    video = state.settings.media_dir / "clips" / "c.mp4"
    video.write_bytes(b"x" * 1000)
    with state.sessions.begin() as db:
        acc = Account(platform="instagram", external_id="IG1", handle="@fenrir")
        db.add(acc)
        db.flush()
        put_secret(db, state.vault, f"account:{acc.id}", "access_token", "TOK")
        put_secret(db, state.vault, f"account:{acc.id}", "token_obtained", str(int(__import__("time").time())))
        put_secret(db, state.vault, "app:r2", "config", json.dumps({
            "account_id": "a" * 32, "access_key": "k" * 20, "secret_key": "s" * 40, "bucket": "clipforge-tmp"}))
        pub = Publication(account_id=acc.id, title="Hola", description="#kesto", video_path=str(video),
                          format="reel", dry_run=False)
        db.add(pub)
        db.flush()
        pid = pub.id
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.host))
        if req.url.host.endswith("r2.cloudflarestorage.com"):
            return httpx.Response(200)
        if req.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "C1"})
        if req.url.path.endswith("/C1"):
            return httpx.Response(200, json={"status_code": "FINISHED"})
        if req.url.path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "M1"})
        return httpx.Response(200, json={"permalink": "https://instagram.com/reel/x"})

    import clipforge.publishing as pubmod
    orig = pubmod.probe
    pubmod.probe = lambda p: type("I", (), {"width": 1080, "height": 1920, "duration": 20.0, "size_bytes": 1000,
                                             "vertical_or_square": True})()
    try:
        h = make_publish_handler(state, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        import clipforge.publishers.instagram as ig
        orig_sleep = ig.asyncio.sleep
        out = asyncio.run(h({"publication_id": pid}))
    finally:
        pubmod.probe = orig
    assert out["id"] == "M1"
    assert ("PUT", "a" * 32 + ".r2.cloudflarestorage.com") in seen
    assert ("DELETE", "a" * 32 + ".r2.cloudflarestorage.com") in seen
    with state.sessions() as db:
        assert db.get(Publication, pid).status == "published"


def test_r2_api_validation(client):
    assert client.post("/api/storage/r2", json={"account_id": "x", "access_key": "k" * 20,
                                                "secret_key": "s" * 40, "bucket": "b"}).status_code == 422
    ok = client.post("/api/storage/r2", json={"account_id": "a" * 32, "access_key": "k" * 20,
                                              "secret_key": "s" * 40, "bucket": "clipforge-tmp"})
    assert ok.status_code == 200 and client.get("/api/storage/r2").json()["bucket"] == "clipforge-tmp"
