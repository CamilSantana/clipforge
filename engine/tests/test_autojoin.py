from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from clipforge.campaigns import autojoin
from clipforge.storage.models import Account, Campaign


def _seed(state):
    with state.sessions.begin() as db:
        db.add(Account(platform="youtube", external_id="a", handle="@deportes", language="en", topic="sports",
                       created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        db.add(Account(platform="youtube", external_id="b", handle="@general", language="en", topic="general",
                       created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        mk = lambda ext, name, topic, cpm, **kw: Campaign(  # noqa: E731
            source="contentrewards", external_id=ext, name=name, topic=topic, url=f"https://contentrewards.com/c/campaigns/{ext}",
            platforms=list(cpm), cpm=cpm, budget_total=kw.get("total", 10000), budget_spent=kw.get("spent", 0),
            brief_text=kw.get("brief", ""), status="active", joined=kw.get("joined", False))
        db.add_all([
            mk("s1", "NBA Highlights", "sports", {"youtube": 1.0, "tiktok": 1.0}),
            mk("s2", "Pickleball", "sports", {"youtube": 1.5}, brief="Post across dedicated Pickleball pages only."),
            mk("s3", "Boxing KOs", "sports", {"youtube": 2.0}, spent=9900),
            mk("t1", "Solo TikTok", "sports", {"tiktok": 3.0}),
            mk("f1", "Trailer film", "film", {"youtube": 2.5}),
            mk("e1", "Clips Hablando de VALOR", "general", {"youtube": 3.0}),
            mk("n1", "NBA FRANCE", "sports", {"youtube": 3.0}, brief="Create edits for French fans. 50%+ French audience required"),  # cine sin canal → va al cupo de General
        ])


def test_candidates_filters_and_order(state):
    _seed(state)
    c = {d["name"]: d for d in autojoin.candidates(state)}
    assert c["NBA Highlights"]["ok"] and c["Trailer film"]["ok"]
    assert c["Trailer film"]["bucket"] == "general" and c["Trailer film"]["accounts"] == ["@general"]
    assert not c["Pickleball"]["ok"] and "dedicadas" in c["Pickleball"]["why_not"][0]
    assert not c["Boxing KOs"]["ok"]          # casi sin presupuesto
    assert not c["Solo TikTok"]["ok"]         # no paga en YouTube
    assert not c["Clips Hablando de VALOR"]["ok"] and not c["NBA FRANCE"]["ok"]
    assert autojoin.candidates(state)[0]["name"] == "Trailer film"   # mejor CPM primero


def test_run_joins_and_notifies(state):
    _seed(state)
    calls, msgs = [], []

    async def joiner(_d, url):
        calls.append(url)
        return {"joined": True}

    async def notify(t):
        msgs.append(t)

    res = asyncio.run(autojoin.run(state, notify, joiner))
    assert set(res["joined"]) == {"Trailer film", "NBA Highlights"}
    assert len(calls) == 2 and len(msgs) == 2 and "se unió" in msgs[0]
    with state.sessions() as db:
        assert db.query(Campaign).filter(Campaign.joined.is_(True)).count() == 2
    # Segunda pasada: no hay más que encajen.
    assert asyncio.run(autojoin.run(state, notify, joiner))["joined"] == []


def test_topic_cap(state):
    _seed(state)
    with state.sessions.begin() as db:
        for i in range(2):
            db.add(Campaign(source="contentrewards", external_id=f"j{i}", name=f"Ya unida {i}", topic="sports",
                            url="https://contentrewards.com/c/campaigns/x", platforms=["youtube"], cpm={"youtube": 1},
                            status="active", joined=True))
    c = {d["name"]: d for d in autojoin.candidates(state)}
    assert not c["NBA Highlights"]["ok"]


def test_preview_endpoint(client, state):
    _seed(state)
    r = client.get("/api/campaigns/autojoin")
    assert r.status_code == 200 and r.json()[0]["name"] == "Trailer film"


def test_notify_manual_once(state):
    from clipforge.campaigns.sync import notify_manual
    with state.sessions.begin() as db:
        c = Campaign(source="contentrewards", external_id="b", name="Bio camp", topic="general", status="active",
                     joined=True, brief_text="Add the link to your bio. Clips from https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz012345",
                     rules={})
        db.add(c)
        db.flush()
        cid = c.id
    msgs = []

    async def notify(t):
        msgs.append(t)

    assert asyncio.run(notify_manual(state, cid, notify))
    assert asyncio.run(notify_manual(state, cid, notify)) == []
    assert len(msgs) == 1 and "bio" in msgs[0] and ".." not in msgs[0]
