import asyncio

import httpx

from clipforge.publishing import make_publish_handler
from clipforge.storage.models import Account, Publication
from clipforge.storage.secrets_repo import put_secret


def test_youtube_resumable_upload_with_resume(state, tmp_path, monkeypatch):
    calls = {"put": 0}
    video = state.settings.data_dir / "media" / "c.mp4"
    video.write_bytes(b"v" * 1000)

    def api(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at"})
        if request.method == "POST" and "upload" in request.url.path:
            assert request.url.params["uploadType"] == "resumable"
            import json as _j
            snip = _j.loads(request.content)["snippet"]
            assert snip["defaultLanguage"] == "en"
            assert "defaultAudioLanguage" not in snip  # audio desconocido: no se inventa
            return httpx.Response(200, headers={"location": "https://upload.example/session1"})
        if request.method == "PUT":
            calls["put"] += 1
            if calls["put"] == 1:  # simula un corte: YouTube solo guardó 400 bytes
                return httpx.Response(308, headers={"range": "bytes=0-399"})
            assert request.headers["content-range"] == "bytes 400-999/1000"
            return httpx.Response(200, json={"id": "VID123"})
        return httpx.Response(404)

    import clipforge.publishing as pubmod
    monkeypatch.setattr(pubmod, "probe", lambda p: _Info())
    with state.sessions.begin() as db:
        acc = Account(platform="youtube", external_id="UC1", handle="@c", language="en")
        db.add(acc)
        db.flush()
        put_secret(db, state.vault, "app:youtube", "client_id", "cid")
        put_secret(db, state.vault, "app:youtube", "client_secret", "sec")
        put_secret(db, state.vault, f"account:{acc.id}", "refresh_token", "rt")
        pub = Publication(account_id=acc.id, title="T", video_path=str(video), format="short", dry_run=False)
        db.add(pub)
        db.flush()
        pub_id = pub.id

    handler = make_publish_handler(state, httpx.AsyncClient(transport=httpx.MockTransport(api)))
    result = asyncio.run(handler({"publication_id": pub_id}))
    assert result["url"] == "https://www.youtube.com/shorts/VID123"
    with state.sessions() as db:
        assert db.get(Publication, pub_id).status == "published"


class _Info:
    width, height, duration, size_bytes = 1080, 1920, 30.0, 1000
    vertical_or_square = True


def test_short_must_be_vertical():
    from clipforge.media_probe import VideoInfo, check_for_format
    assert check_for_format(VideoInfo(1920, 1080, 30, 1), "short")
    assert not check_for_format(VideoInfo(1080, 1920, 59, 1), "short")
    assert check_for_format(VideoInfo(1080, 1920, 2, 1), "reel")
