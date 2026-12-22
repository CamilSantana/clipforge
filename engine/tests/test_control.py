"""Centro de control: plataformas, web de campañas por cuenta, pausa y entregas."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from clipforge import autopilot
from clipforge.api.app import create_app
from clipforge.campaigns import autojoin, source_scan
from clipforge.control import load_control, release_stuck, save_control
from clipforge.publishing import make_publish_dead_hook, make_publish_handler
from clipforge.storage.models import Account, Campaign, Clip, Job, Publication, SourceVideo
from clipforge.storage.secrets_repo import get_secret, put_secret

NOW = datetime(2026, 12, 15, 17, 30, tzinfo=UTC)  # dentro de una hora de oro
OLD = datetime(2026, 1, 1, tzinfo=UTC)


def seed(state, *, accounts=1, topics=None):
    """Una campaña de cada web con un clip listo. Clip 1 = Content Rewards, clip 2 = Clipeamos."""
    with state.sessions.begin() as db:
        for i in range(accounts):
            db.add(Account(platform="youtube", external_id=f"y{i}", handle=f"@c{i}", language="en", created_at=OLD,
                           topic=topics[i] if topics else None))
        for source in ("contentrewards", "clipeamos"):
            camp = Campaign(source=source, external_id=source, name=f"Camp {source}", platforms=["youtube"],
                            cpm={"youtube": 1.0}, rules={}, joined=True, topic="gaming", url="https://example.com/c")
            db.add(camp)
            db.flush()
            src = SourceVideo(kind="file", origin=source, language="en", status="analyzed", campaign_id=camp.id)
            db.add(src)
            db.flush()
            db.add(Clip(source_id=src.id, start=0, end=30, score=70, status="ready", title=f"Clip {source}",
                        video_path="/tmp/x.mp4", score_detail={"duration": 30}))


def planned_sources(state, now=NOW):
    with state.sessions() as db:
        return [db.get(Campaign, d["campaign_id"]).source for d in autopilot.plan(state, now)]


@pytest.mark.parametrize("mode", ["contentrewards", "clipeamos"])
def test_account_only_publishes_for_its_source(client, state, mode):
    seed(state)
    assert client.post("/api/accounts/1/settings", json={"works_for": mode}).status_code == 200
    assert planned_sources(state) == [mode]
    with state.sessions.begin() as db:  # sin clips de su web no toma los de la otra
        db.get(Clip, 1 if mode == "contentrewards" else 2).status = "discarded"
    assert planned_sources(state) == []


def test_both_publishes_for_the_two_at_once(state):
    seed(state, accounts=2)
    assert sorted(planned_sources(state)) == ["clipeamos", "contentrewards"]


def test_switches_stop_a_source_or_a_platform(client, state):
    seed(state, accounts=2)
    client.post("/api/control", json={"sources": {"clipeamos": False}})
    assert planned_sources(state) == ["contentrewards"]
    client.post("/api/control", json={"platforms": {"youtube": False}})
    assert planned_sources(state) == []
    assert load_control(state)["platforms"] == {"youtube": False, "instagram": True}


def test_change_releases_scheduled_uploads_and_frees_the_clip(client, state):
    seed(state)
    asyncio.run(autopilot.tick(state, now=NOW))
    with state.sessions() as db:
        source = db.get(Campaign, db.get(Publication, 1).campaign_id).source
    other = {"contentrewards": "clipeamos", "clipeamos": "contentrewards"}[source]
    r = client.post("/api/accounts/1/settings", json={"works_for": other}).json()
    assert r["released"] == 1
    assert planned_sources(state) == [other]
    client.post("/api/accounts/1/settings", json={"works_for": source})
    assert planned_sources(state) == [source]  # el clip soltado se puede volver a usar


def test_paused_channel_keeps_its_topic(client, state):
    """Pausar el canal de gaming no manda sus campañas a los canales General."""
    seed(state, accounts=2, topics=["gaming", "general"])
    client.post("/api/accounts/1/settings", json={"paused": True})
    assert planned_sources(state) == []
    client.post("/api/accounts/1/settings", json={"paused": False})
    assert planned_sources(state)


def test_topic_without_channel_for_that_source_goes_to_general(client, state):
    seed(state, accounts=2, topics=["gaming", "general"])
    client.post("/api/accounts/1/settings", json={"works_for": "clipeamos"})
    decisions = {d["account_id"]: d["campaign_id"] for d in autopilot.plan(state, NOW)}
    assert decisions == {1: 2, 2: 1}


def test_cancelled_clip_does_not_come_back_or_brake(client, state):
    seed(state)
    with state.sessions.begin() as db:
        db.get(Clip, 2).status = "discarded"
    asyncio.run(autopilot.tick(state, now=NOW))
    assert client.post("/api/publications/1/cancel").status_code == 200
    assert autopilot.plan(state, NOW) == []
    with state.sessions.begin() as db:
        for _ in range(3):
            db.add(Publication(account_id=1, title="t", video_path="x", status="cancelled", auto=True))
    assert not autopilot.check_brake(state, autopilot.load_config(state), NOW).on


def test_brake_ignores_scheduled_and_expires(state):
    seed(state)
    with state.sessions.begin() as db:
        for i in range(3):
            db.add(Publication(account_id=1, title="t", video_path="x", status="failed", auto=True,
                               scheduled_at=NOW - timedelta(hours=1)))
        db.add(Publication(account_id=1, title="t", video_path="x", status="pending", auto=True, scheduled_at=NOW))
    config = autopilot.load_config(state)
    assert autopilot.check_brake(state, config, NOW).on
    assert not autopilot.check_brake(state, config, NOW + timedelta(days=2)).on


def test_settings_validation_and_bulk(client, state):
    seed(state, accounts=3)
    assert client.post("/api/accounts/1/settings", json={"works_for": "whop"}).status_code == 422
    assert client.post("/api/accounts/1/settings", json={"workz_for": "both"}).status_code == 422
    assert client.post("/api/accounts/1/settings", json={}).status_code == 422
    r = client.post("/api/accounts/bulk", json={"account_ids": [1, 99], "settings": {"daily_cap": 5}})
    assert r.status_code == 404
    with state.sessions() as db:
        assert db.get(Account, 1).daily_cap == 3  # todo o nada
    r = client.post("/api/accounts/bulk", json={"account_ids": [1, 2], "settings": {"daily_cap": 5}})
    assert r.json()["changed"] == 2
    with state.sessions() as db:
        assert [db.get(Account, i).daily_cap for i in (1, 2, 3)] == [5, 5, 3]


def test_viewer_cannot_change_anything(client, state):
    seed(state)
    token = client.post("/api/devices", json={"name": "Cel"}).json()["token"]
    viewer = TestClient(client.app, base_url="http://127.0.0.1", headers={"Authorization": f"Bearer {token}"})
    assert viewer.get("/api/control").status_code == 200
    for path, body in (("/api/control", {}), ("/api/accounts/1/settings", {"paused": True}),
                       ("/api/accounts/bulk", {"account_ids": [1], "settings": {"paused": True}}),
                       ("/api/accounts/1/disconnect", None), ("/api/publications/1/delivered", None)):
        assert viewer.post(path, json=body).status_code == 403


def test_disconnect_forgets_tokens_and_hides_account(client, state):
    seed(state)
    with state.sessions.begin() as db:
        put_secret(db, state.vault, "account:1", "refresh_token", "rt")
    assert client.post("/api/accounts/1/disconnect").status_code == 200
    with state.sessions() as db:
        assert get_secret(db, state.vault, "account:1", "refresh_token") is None
    assert client.get("/api/accounts").json() == []
    assert client.get("/api/overview").json()["accounts"] == 0
    assert client.post("/api/accounts/1/settings", json={"paused": False}).status_code == 404


def test_global_pause_survives_restart(client, settings):
    client.post("/api/control/pause")
    again = create_app(settings, start_worker=False)
    assert again.state.cf.worker.paused is True


def test_board_reports_platforms_and_sources(client, state):
    seed(state)
    with state.sessions.begin() as db:
        db.add(Publication(account_id=1, title="t", video_path="x", status="published", campaign_id=2, views=2000,
                           published_at=NOW))
    board = client.get("/api/accounts/board").json()
    acc = board["accounts"][0]
    assert acc["works_for"] == "both" and {c["source"] for c in acc["campaigns"]} == {"contentrewards", "clipeamos"}
    by = {s["id"]: s for s in board["summary"]["sources"]}
    assert by["clipeamos"] | {"published": 1, "views": 2000, "earned": 2.0, "campaigns": 1} == by["clipeamos"]
    assert by["contentrewards"]["published"] == 0
    client.post("/api/accounts/1/settings", json={"paused": True})
    acc = client.get("/api/accounts/board").json()["accounts"][0]
    assert acc["state"] == "paused" and "pausaste" in acc["why"]


def test_autojoin_and_scan_respect_the_source(state):
    seed(state)
    with state.sessions.begin() as db:
        db.add(Campaign(source="contentrewards", external_id="n", name="New game", platforms=["youtube"],
                        cpm={"youtube": 1.0}, rules={}, topic="gaming", url="https://contentrewards.com/c/x",
                        budget_total=1000, budget_spent=0))
    assert any(c["ok"] for c in autojoin.candidates(state))
    save_control(state, sources={"contentrewards": False})
    assert not any(c["ok"] for c in autojoin.candidates(state))
    assert asyncio.run(source_scan.scan(state))["campaigns"] == 1


# ---------- subidas ----------

class _Info:
    width, height, duration, size_bytes = 1080, 1920, 30.0, 1000
    vertical_or_square = True


@pytest.fixture()
def pub(state, monkeypatch):
    import clipforge.publishing as mod
    monkeypatch.setattr(mod, "probe", lambda p: _Info())
    seed(state)
    video = state.settings.media_dir / "clips" / "c.mp4"
    video.write_bytes(b"v" * 100)
    with state.sessions.begin() as db:
        put_secret(db, state.vault, "app:youtube", "client_id", "cid")
        put_secret(db, state.vault, "app:youtube", "client_secret", "sec")
        put_secret(db, state.vault, "account:1", "refresh_token", "rt")
        for _ in range(2):
            db.add(Publication(account_id=1, title="Gran final", video_path=str(video), dry_run=False, clip_id=2,
                               campaign_id=2, auto=True, scheduled_at=datetime.now(UTC)))
    return 1


def run(state, pub_id, api, notes=None):
    async def notify(text):
        if notes is not None:
            notes.append(text)
    http = httpx.AsyncClient(transport=httpx.MockTransport(api))
    return asyncio.run(make_publish_handler(state, http, notify)({"publication_id": pub_id}))


def _never(request):
    raise AssertionError(f"No debía llamar a {request.url}")


def test_paused_account_does_not_upload_what_was_scheduled(state, pub):
    with state.sessions.begin() as db:
        db.get(Account, 1).paused = True
    assert "released" in run(state, pub, _never)
    with state.sessions() as db:
        assert db.get(Publication, pub).status == "released"


def test_late_upload_is_rescheduled_not_burst(state, pub):
    with state.sessions.begin() as db:
        db.get(Publication, pub).scheduled_at = datetime.now(UTC) - timedelta(hours=9)
    assert "Se pasó su hora" in run(state, pub, _never)["released"]


def test_expired_permission_stops_only_that_account_and_warns_once(state, pub):
    notes = []

    def api(request):
        return httpx.Response(400, json={"error": "invalid_grant"})
    assert run(state, pub, api, notes)["needs_reauth"] == "@c0"
    with state.sessions() as db:
        assert db.get(Account, 1).status == "needs_reauth"
        assert [db.get(Publication, i).status for i in (1, 2)] == ["released", "released"]
    assert len(notes) == 1 and "Vuelve a conectarla" in notes[0]
    assert not autopilot.check_brake(state, autopilot.load_config(state), datetime.now(UTC)).on


def _youtube(uploads, found=None):
    def api(request):
        path = request.url.path
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at"})
        if path.endswith("/channels"):
            return httpx.Response(200, json={"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU"}}}]})
        if path.endswith("/playlistItems"):
            return httpx.Response(200, json={"items": [found] if found else []})
        if request.method == "POST":
            uploads.append(request.content)
            return httpx.Response(200, headers={"location": "https://upload.example/s"})
        return httpx.Response(200, json={"id": "NEWVIDEO001"})
    return api


@pytest.mark.parametrize("already_there", [True, False])
def test_interrupted_upload_is_not_duplicated(state, pub, already_there):
    started = datetime.now(UTC) - timedelta(minutes=10)
    with state.sessions.begin() as db:
        db.get(Publication, pub).upload_started_at = started
    item = {"snippet": {"title": "Gran final", "publishedAt": (started + timedelta(minutes=1)).isoformat(),
                        "resourceId": {"videoId": "OLDVIDEO001"}}}
    uploads = []
    out = run(state, pub, _youtube(uploads, item if already_there else None))
    assert out["video_id"] == ("OLDVIDEO001" if already_there else "NEWVIDEO001")
    assert len(uploads) == (0 if already_there else 1)


def test_clipeamos_clip_waits_in_the_delivery_tray(client, state, pub):
    notes, uploads = [], []
    run(state, pub, _youtube(uploads), notes)
    assert b'"categoryId":"20"' in uploads[0].replace(b": ", b":")  # campaña de gaming
    assert "NEWVIDEO001" in notes[0]
    group = client.get("/api/deliveries").json()[0]
    assert group["campaign"] == "Camp clipeamos" and group["items"][0]["url"].endswith("NEWVIDEO001")
    with state.sessions() as db:
        assert not db.query(Job).filter(Job.kind == "cr_submit").count()
    assert client.post(f"/api/publications/{pub}/delivered").status_code == 200
    assert client.get("/api/deliveries").json() == []
    assert client.post(f"/api/publications/{pub}/delivered").status_code == 409


def test_dead_job_and_lost_job_do_not_leave_zombies(state, pub):
    make_publish_dead_hook(state)({"publication_id": 1}, "sin internet")
    with state.sessions.begin() as db:
        assert db.get(Publication, 1).status == "failed"
        db.get(Publication, 2).created_at = OLD
        db.get(Publication, 2).scheduled_at = OLD
    assert release_stuck(state) == [2]


def test_scheduled_upload_with_a_live_job_is_kept(state, pub):
    with state.sessions.begin() as db:
        db.get(Publication, 1).scheduled_at = db.get(Publication, 1).created_at = OLD
        db.get(Publication, 2).status = "published"
    state.queue.enqueue("publish", {"publication_id": 1}, resource="net", delay=timedelta(hours=1))
    assert release_stuck(state) == []


def test_board_says_when_the_only_source_is_off(client, state):
    seed(state)
    client.post("/api/accounts/1/settings", json={"works_for": "clipeamos"})
    client.post("/api/control", json={"sources": {"clipeamos": False}})
    acc = client.get("/api/accounts/board").json()["accounts"][0]
    assert acc["state"] == "paused" and acc["why"] == "Clipeamos está apagado en el centro de control"


def test_old_discards_do_not_brake_forever(state):
    seed(state)
    with state.sessions.begin() as db:
        for _ in range(10):
            db.add(Clip(source_id=1, start=0, end=9, score=10, status="discarded", created_at=NOW))
    config = autopilot.load_config(state)
    assert autopilot.check_brake(state, config, NOW).on
    assert not autopilot.check_brake(state, config, NOW + timedelta(days=4)).on
