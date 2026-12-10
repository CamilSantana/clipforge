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


def fake_meta(request: httpx.Request) -> httpx.Response:
    p = request.url.path
    if p.endswith("/oauth/access_token"):
        assert request.method == "GET" and request.url.params["code"] == "abc"
        assert "code_verifier" not in request.url.params
        return httpx.Response(200, json={"access_token": "suat-secret", "token_type": "bearer"})
    if p.endswith("/me/assigned_instagram_accounts"):
        return httpx.Response(200, json={"data": [{"id": "1784", "username": "clipsmx"},
                                                  {"id": "1785", "username": "clipsus"}]})
    return httpx.Response(404)


def test_instagram_unified_login(state):
    oauth = OAuthManager(state, httpx.AsyncClient(transport=httpx.MockTransport(fake_meta)))
    oauth.set_client("instagram", "123456789", "metasecret", "994757396694008")
    redirect = "https://localhost:8766/oauth/callback/instagram"
    q = parse_qs(urlparse(oauth.start("instagram", redirect)).query)
    assert q["config_id"] == ["994757396694008"] and q["override_default_response_type"] == ["true"]
    assert "scope" not in q and "code_challenge" not in q and q["redirect_uri"] == [redirect]
    ids = asyncio.run(oauth.finish("instagram", q["state"][0], "abc"))
    assert len(ids) == 2
    with state.sessions() as db:
        acc = db.get(Account, ids[0])
        assert acc.handle == "@clipsmx" and acc.external_id == "1784"
        assert get_secret(db, state.vault, f"account:{acc.id}", "access_token") == "suat-secret"


def test_set_client_keeps_secret_when_blank(state):
    oauth = OAuthManager(state)
    with pytest.raises(OAuthError):
        oauth.set_client("instagram", "123456789", "", "1")
    oauth.set_client("instagram", "123456789", "metasecret", "1")
    oauth.set_client("instagram", "123456789", "", "994757396694008")
    assert oauth._client("instagram") == ("123456789", "metasecret")
    assert oauth._config_id("instagram") == "994757396694008"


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
