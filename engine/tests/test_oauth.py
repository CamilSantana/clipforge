import asyncio
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from clipforge.oauth import OAuthError, OAuthManager
from clipforge.storage.models import Account
from clipforge.storage.secrets_repo import get_secret


def fake_google(request: httpx.Request) -> httpx.Response:
    if request.url.host == "oauth2.googleapis.com":
        body = parse_qs(request.content.decode())
        assert body["code_verifier"][0] and body["code"] == ["abc"]
        return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt-secret"})
    if request.url.path.endswith("/channels"):
        assert request.headers["authorization"] == "Bearer at"
        return httpx.Response(200, json={"items": [{"id": "UC1", "snippet": {"title": "Canal", "customUrl": "@canal"}}]})
    return httpx.Response(404)


def test_youtube_flow_stores_encrypted_refresh_token(state):
    oauth = OAuthManager(state, httpx.AsyncClient(transport=httpx.MockTransport(fake_google)))
    oauth.set_client("youtube", "cid.apps.googleusercontent.com", "csecret")
    url = oauth.start("youtube", "http://127.0.0.1:8765/oauth/callback/youtube")
    q = parse_qs(urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    ids = asyncio.run(oauth.finish("youtube", q["state"][0], "abc"))
    with state.sessions() as db:
        acc = db.get(Account, ids[0])
        assert acc.handle == "@canal"
        assert get_secret(db, state.vault, f"account:{acc.id}", "refresh_token") == "rt-secret"
        from clipforge.storage.models import Secret
        assert all(b"rt-secret" not in s.blob for s in db.query(Secret).all())


def test_state_is_single_use_and_provider_bound(state):
    oauth = OAuthManager(state, httpx.AsyncClient(transport=httpx.MockTransport(fake_google)))
    oauth.set_client("youtube", "cid.apps.googleusercontent.com", "csecret")
    st = parse_qs(urlparse(oauth.start("youtube", "http://127.0.0.1/cb")).query)["state"][0]
    with pytest.raises(OAuthError):
        asyncio.run(oauth.finish("instagram", st, "abc"))
    with pytest.raises(OAuthError):
        asyncio.run(oauth.finish("youtube", st, "abc"))  # ya se consumió


def test_start_requires_client_config(state):
    with pytest.raises(OAuthError):
        OAuthManager(state).start("youtube", "http://127.0.0.1/cb")


def test_callback_with_bad_state_is_rejected(client):
    r = client.get("/oauth/callback/youtube", params={"state": "x", "code": "y"})
    assert r.status_code == 400 and "caducado" in r.text


def test_provider_endpoints_need_admin(client):
    assert client.get("/api/providers").json() == {"youtube": {"configured": False},
                                                    "instagram": {"configured": False}}
    r = client.post("/api/providers/youtube/client", json={"client_id": "abcdef", "client_secret": "ghijkl"})
    assert r.status_code == 200
    assert client.post("/api/oauth/youtube/start").json()["url"].startswith("https://accounts.google.com/")


def test_instagram_uses_config_id_and_https_bounce(state):
    oauth = OAuthManager(state, httpx.AsyncClient(transport=httpx.MockTransport(fake_google)))
    oauth.set_client("instagram", "123456789", "metasecret", "2205280860076888")
    url = oauth.start("instagram", "https://localhost:8766/oauth/callback/instagram")
    q = parse_qs(urlparse(url).query)
    assert q["config_id"] == ["2205280860076888"]
    assert "scope" not in q
    assert q["redirect_uri"] == ["https://localhost:8766/oauth/callback/instagram"]


def test_https_bounce_forwards_only_instagram(tmp_path):
    from starlette.testclient import TestClient

    from clipforge.https_bounce import build_app, ensure_cert
    cert, key = ensure_cert(tmp_path)
    assert cert.read_text().startswith("-----BEGIN CERTIFICATE")
    assert ensure_cert(tmp_path) == (cert, key)  # se reutiliza
    c = TestClient(build_app(8765))
    r = c.get("/oauth/callback/instagram", params={"code": "abc", "state": "st", "extra": "x"},
              follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "http://127.0.0.1:8765/oauth/callback/instagram?code=abc&state=st"
    assert c.get("/oauth/callback/youtube", follow_redirects=False).status_code == 404
