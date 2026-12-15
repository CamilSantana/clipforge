from __future__ import annotations

from datetime import UTC, datetime

from clipforge import activity, autopilot
from clipforge.storage.models import Account, Campaign, Clip, Publication, SourceVideo

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)


def _seed(state, *, ready=True, src_path=None):
    with state.sessions.begin() as db:
        a = Account(platform="youtube", external_id="y1", handle="@musica", language="en", daily_cap=3,
                    topic="music", created_at=datetime(2026, 1, 1, tzinfo=UTC))
        b = Account(platform="youtube", external_id="y2", handle="@juegos", language="en", daily_cap=3,
                    topic="gaming", created_at=datetime(2026, 1, 1, tzinfo=UTC))
        db.add_all([a, b])
        camp = Campaign(source="manual", external_id="m", name="Banda Live", platforms=["youtube"], topic="music",
                        cpm={"youtube": 1.0}, rules={}, joined=True, budget_total=1000, budget_spent=0)
        open_ = Campaign(source="manual", external_id="g", name="Juego X", platforms=["youtube"], topic="gaming",
                         cpm={"youtube": 1.0}, rules={}, joined=False, budget_total=1000, budget_spent=0)
        db.add_all([camp, open_])
        db.flush()
        src = SourceVideo(kind="file", origin="x.mp4", language="en", status="analyzed", campaign_id=camp.id,
                          path=src_path)
        db.add(src)
        db.flush()
        db.add(Clip(source_id=src.id, start=0, end=30, score=90, status="ready" if ready else "candidate",
                    title="Gran final", video_path="/tmp/x.mp4" if ready else None, score_detail={"lang": "en"}))
    return camp.id


def test_board_states_and_topics(state):
    _seed(state)
    board = autopilot.accounts_board(state, NOW)
    by = {a["handle"]: a for a in board["accounts"]}
    assert by["@musica"]["campaigns"][0]["name"] == "Banda Live"
    assert by["@musica"]["ready_clips"] == 1 and by["@musica"]["state"] == "ok"
    assert by["@musica"]["cap"] >= 1 and by["@musica"]["today"] == 0
    assert by["@juegos"]["state"] == "idle"
    topics = {t["topic"]: t for t in board["topics"]}
    assert topics["music"]["covered"] and topics["music"]["ready_clips"] == 1
    assert not topics["gaming"]["covered"] and topics["gaming"]["available"] == 1


def test_board_next_and_starving_refill(state, tmp_path):
    video = tmp_path / "src.mp4"
    video.write_bytes(b"x")
    _seed(state, ready=False, src_path=str(video))
    board = autopilot.accounts_board(state, NOW)
    acc = next(a for a in board["accounts"] if a["handle"] == "@musica")
    assert acc["state"] == "starving" and acc["next_window"]
    picked = autopilot.refill_starving(state, autopilot.load_config(state), NOW)
    assert len(picked) == 1
    with state.sessions() as db:
        assert db.get(Clip, picked[0]).status == "rendering"
        db_pub = Publication(account_id=1, title="Gran final", video_path="/tmp/x.mp4",
                             scheduled_at=NOW, auto=True)
    with state.sessions.begin() as db:
        db.add(db_pub)
    acc = next(a for a in autopilot.accounts_board(state, NOW)["accounts"] if a["handle"] == "@musica")
    assert acc["next"]["title"] == "Gran final" and acc["state"] == "ok"


def test_activity_describe_and_now(state):
    cid = _seed(state)
    with state.sessions.begin() as db:
        db.add(Publication(account_id=1, title="Gran final", video_path="/tmp/x.mp4", clip_id=1,
                           campaign_id=cid, auto=True))
    with state.sessions() as db:
        assert activity.describe(db, "publish", {"publication_id": 1}) == "Subiendo el clip “Gran final” a @musica"
        assert "Content Rewards" in activity.describe(db, "cr_submit", {"publication_id": 1})
    state.worker.current["net"] = {"job_id": 9, "kind": "publish", "payload": {"publication_id": 1},
                                   "since": NOW.isoformat()}
    state.queue.enqueue("render", {"clip_id": 1})
    now = activity.now_doing(state)
    assert now["running"][0]["text"].startswith("Subiendo el clip")
    assert now["queued"][0]["kind"] == "render" and now["next"]
    state.worker.current.clear()


def test_board_endpoints(client, state):
    _seed(state)
    r = client.get("/api/accounts/board")
    assert r.status_code == 200 and {"accounts", "topics", "alerts"} <= set(r.json())
    r = client.get("/api/activity/now")
    assert r.status_code == 200 and "running" in r.json()


def test_refill_skips_sources_gone_from_disk(state, tmp_path):
    _seed(state, ready=False, src_path=str(tmp_path / "borrado.mp4"))
    assert autopilot.refill_starving(state, autopilot.load_config(state), NOW) == []
