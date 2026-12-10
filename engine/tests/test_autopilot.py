from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from clipforge import autopilot
from clipforge.storage.models import Account, Campaign, Clip, Publication, SourceVideo


def seed(state, *, accounts=1, clips=3, lang="es", campaign_rules=None, scores=(90, 70, 60)):
    with state.sessions.begin() as db:
        accs = []
        for i in range(accounts):
            a = Account(platform="youtube", external_id=f"yt{i}", handle=f"canal{i}", language=lang, daily_cap=3,
                        created_at=datetime(2026, 1, 1, tzinfo=UTC))
            db.add(a)
            accs.append(a)
        camp = None
        if campaign_rules is not None:
            camp = Campaign(source="manual", external_id="k", name="Kesto", platforms=["youtube"],
                            cpm={"youtube": 0.5}, rules=campaign_rules, joined=True, budget_total=1000, budget_spent=0)
            db.add(camp)
            db.flush()
        src = SourceVideo(kind="file", origin="x.mp4", language=lang, status="analyzed",
                          campaign_id=camp.id if camp else None)
        db.add(src)
        db.flush()
        for i in range(clips):
            db.add(Clip(source_id=src.id, start=0, end=30, score=scores[i % len(scores)], status="ready",
                        title=f"Clip {i}", video_path="/tmp/none.mp4", score_detail={"duration": 30}))
    return accs


def test_golden_slot_and_warmup():
    after = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)  # 11:00 en Santo Domingo
    slot = autopilot.next_golden_slot(after, "es")
    assert slot == datetime(2026, 12, 10, 16, 0, tzinfo=UTC)  # 12:00 local
    late = autopilot.next_golden_slot(datetime(2026, 12, 11, 3, 0, tzinfo=UTC), "es")  # 23:00 local
    assert late.astimezone(UTC).hour == 16  # siguiente día 12:00 local
    acc = Account(platform="youtube", external_id="x", handle="h", daily_cap=5,
                  created_at=datetime(2026, 12, 9, tzinfo=UTC))
    assert autopilot.warmup_cap(acc, autopilot.DEFAULTS, datetime(2026, 12, 10, tzinfo=UTC)) == 1


def test_plan_respects_caps_gap_and_language(state):
    seed(state, accounts=1, clips=3)
    now = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    d = autopilot.plan(state, now)
    assert len(d) == 1 and d[0]["clip_id"] and d[0]["slot"] >= now
    # Con una publicación ya programada, la siguiente respeta la separación mínima.
    with state.sessions.begin() as db:
        db.add(Publication(account_id=1, title="t", video_path="x", clip_id=d[0]["clip_id"],
                           scheduled_at=d[0]["slot"], auto=True))
    d2 = autopilot.plan(state, now)
    assert d2 and d2[0]["slot"] >= d[0]["slot"] + timedelta(minutes=180)
    assert d2[0]["clip_id"] != d[0]["clip_id"]


def test_plan_skips_other_language(state):
    seed(state, accounts=1, clips=2, lang="es")
    with state.sessions.begin() as db:
        db.get(Account, 1).language = "en"
    assert autopilot.plan(state, datetime(2026, 12, 10, 15, tzinfo=UTC)) == []


def test_plan_applies_campaign_rules(state):
    seed(state, campaign_rules={"required_hashtags": ["#kesto"], "min_duration": 15})
    d = autopilot.plan(state, datetime(2026, 12, 10, 15, tzinfo=UTC))
    assert d[0]["campaign_id"] and "#kesto" in d[0]["description"]
    with state.sessions.begin() as db:
        db.get(Campaign, 1).rules = {"min_duration": 45}
    assert autopilot.plan(state, datetime(2026, 12, 10, 15, tzinfo=UTC)) == []


def test_double_bet_only_for_top_clips(state):
    seed(state, accounts=2, clips=1, scores=(90,))
    d = autopilot.plan(state, datetime(2026, 12, 10, 15, tzinfo=UTC))
    assert len(d) == 2 and d[0]["clip_id"] == d[1]["clip_id"] and d[1]["title"] != d[0]["title"]


def test_tick_schedules_and_brakes(state):
    seed(state, accounts=1, clips=2)
    out = asyncio.run(autopilot.tick(state, now=datetime(2026, 12, 10, 15, tzinfo=UTC)))
    assert out["scheduled"]
    with state.sessions.begin() as db:
        for i in range(3):
            db.add(Publication(account_id=1, title="t", video_path="x", status="failed", auto=True))
    msgs = []

    async def notify(t):
        msgs.append(t)

    out = asyncio.run(autopilot.tick(state, notify, now=datetime(2026, 12, 10, 15, tzinfo=UTC)))
    assert out.get("brake") and msgs
    asyncio.run(autopilot.tick(state, notify, now=datetime(2026, 12, 10, 15, tzinfo=UTC)))
    assert len(msgs) == 1  # avisa una sola vez por el mismo motivo


def test_autopilot_api(client, state):
    seed(state, accounts=1, clips=1)
    r = client.get("/api/autopilot").json()
    assert r["config"]["enabled"] and r["dry_run"] and r["accounts"][0]["cap_today"] == 3
    assert client.post("/api/autopilot", json={"min_score": 95}).json()["min_score"] == 95
    assert client.get("/api/autopilot").json()["preview"] == []
    assert client.post("/api/accounts/1/settings", json={"daily_cap": 5, "min_gap_minutes": 10}).status_code == 422
    assert client.post("/api/accounts/1/settings", json={"daily_cap": 5}).status_code == 200


def test_accounts_never_publish_at_the_same_time(state):
    seed(state, accounts=8, clips=12, scores=(90, 80, 70, 60))
    now = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    d = autopilot.plan(state, now)
    assert len(d) == 8
    slots = sorted(x["slot"] for x in d)
    gaps = [(b - a) for a, b in zip(slots, slots[1:])]
    assert all(g >= autopilot.PLATFORM_GAP for g in gaps)
    # Y respetan lo que ya estaba programado en otras cuentas.
    with state.sessions.begin() as db:
        for x in d:
            db.add(Publication(account_id=x["account_id"], title="t", video_path="x", clip_id=x["clip_id"],
                               scheduled_at=x["slot"], auto=True))
    assert autopilot.spread_slot(slots[0], slots, "es") not in slots
