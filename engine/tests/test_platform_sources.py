"""Canales y directos: solo lo que autoriza el brief, dentro de sus fechas."""

import asyncio

import pytest

from clipforge.campaigns.rules import parse_brief
from clipforge.clips import platform
from clipforge.clips.sources import SourceError
from clipforge.storage.models import Campaign, SourceVideo

RULES = {"source_channels": ["https://www.youtube.com/@TJR", "https://www.twitch.tv/clix"],
         "source_from": "2026-12-01", "source_to": "2026-12-06"}


def test_canonical_and_links():
    assert platform.canonical("https://youtu.be/abc")["video"] == "abc"
    assert platform.canonical("https://www.youtube.com/@TJR/videos")["channel"] == "@tjr"
    assert platform.canonical("https://www.twitch.tv/videos/123")["video"] == "123"
    assert platform.canonical("https://www.twitch.tv/someone/clip/Xyz") is None
    assert platform.canonical("https://evil.com/@TJR") is None
    r = parse_brief("Clip https://www.youtube.com/@TJR streams from Dec 1 to Dec 6. Mention @brand")
    assert r.source_channels == ["https://www.youtube.com/@TJR"] and r.required_mentions == ["@brand"]
    assert r.source_to.endswith("-12-06")


def test_check_channel_dates_and_live():
    ok = {"id": "v1", "channel_url": "https://www.youtube.com/@TJR", "upload_date": "20261203"}
    platform.check("https://www.youtube.com/watch?v=v1", ok, RULES)
    with pytest.raises(SourceError):  # otro canal
        platform.check("https://www.youtube.com/watch?v=v2", {**ok, "id": "v2", "channel_url": "https://www.youtube.com/@otro"}, RULES)
    with pytest.raises(SourceError):  # fuera de fechas
        platform.check("https://www.youtube.com/watch?v=v1", {**ok, "upload_date": "20261120"}, RULES)
    with pytest.raises(platform.LiveNotFinished):
        platform.check("https://www.youtube.com/watch?v=v1", {**ok, "is_live": True}, RULES)
    tw = {"id": "v9", "uploader_id": "clix", "timestamp": 1765065600}  # 2025-12-07 → fuera
    with pytest.raises(SourceError):
        platform.check("https://www.twitch.tv/videos/9", tw, RULES)


def test_api_rejects_unlisted_channel(client, state):
    with state.sessions.begin() as db:
        db.add(Campaign(source="manual", external_id="t1", name="TJR", rules=RULES, joined=True))
    h = client.headers
    with state.sessions() as db:
        cid = db.query(Campaign).one().id
    bad = client.post("/api/sources", json={"url": "https://www.youtube.com/@otro", "campaign_id": cid})
    assert bad.status_code == 422
    none = client.post("/api/sources", json={"url": "https://www.youtube.com/watch?v=x"})
    assert none.status_code == 422
    good = client.post("/api/sources", json={"url": "https://www.youtube.com/watch?v=x", "campaign_id": cid})
    assert good.status_code == 201, good.text
    with state.sessions() as db:
        assert db.get(SourceVideo, good.json()["source_id"]).kind == "platform"
    assert h is not None


def test_scan_queues_new_videos_in_range(state):
    from clipforge.campaigns.source_scan import scan
    with state.sessions.begin() as db:
        db.add(Campaign(source="manual", external_id="t2", name="TJR", rules=RULES, joined=True))
        db.add(Campaign(source="manual", external_id="t3", name="No unida", rules=RULES, joined=False))

    def fake(url, flat=False, limit=15):
        if "youtube" in url and url.endswith("/videos"):
            return {"entries": [
                {"url": "https://www.youtube.com/watch?v=a", "upload_date": "20261202"},
                {"url": "https://www.youtube.com/watch?v=b", "upload_date": "20261110"},
                {"url": "https://www.youtube.com/watch?v=c"}]}
        return {"entries": []}

    res = asyncio.run(scan(state, extractor=fake))
    assert res["added"] == 2  # a (en fechas) y c (sin fecha: se comprueba al importar); b fuera
    again = asyncio.run(scan(state, extractor=fake))
    assert again["added"] == 0
