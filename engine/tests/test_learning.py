from __future__ import annotations

import asyncio
import shutil
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from clipforge import learning
from clipforge.storage.models import (Account, Campaign, Clip, Publication, PublicationMetric, SourceVideo,
                                      StyleGene)
from clipforge.storage.secrets_repo import put_secret


def seed_pub(state, views=None, genes=None, campaign=True):
    with state.sessions.begin() as db:
        acc = Account(platform="youtube", external_id="yt", handle="canal", language="es")
        db.add(acc)
        camp = Campaign(source="manual", external_id="k", name="Kesto", platforms=["youtube"],
                        cpm={"youtube": 0.5}, max_per_clip=1.0, rules={"min_views": 1000}) if campaign else None
        if camp:
            db.add(camp)
        db.flush()
        src = SourceVideo(kind="file", origin="x", status="analyzed")
        db.add(src)
        db.flush()
        clip = Clip(source_id=src.id, start=0, end=30, score=80, status="published", title="t",
                    score_detail={"gancho": 1.2, "texto": 0.5, "audio": 1.0, "visual": 0.1, "ia": 7,
                                  "genes": genes or {"emojis": "si", "duracion": "15-25"}})
        db.add(clip)
        db.flush()
        pub = Publication(account_id=acc.id, title="t", video_path="x", status="published", external_id="VID",
                          clip_id=clip.id, campaign_id=camp.id if camp else None, views=views, dry_run=False)
        db.add(pub)
        db.flush()
        put_secret(db, state.vault, "app:youtube", "client_id", "cid")
        put_secret(db, state.vault, "app:youtube", "client_secret", "sec")
        put_secret(db, state.vault, f"account:{acc.id}", "refresh_token", "rt")
        return pub.id


def test_estimate_earnings_rules():
    camp = Campaign(cpm={"youtube": 0.5}, max_per_clip=1.0, rules={"min_views": 1000})
    assert learning.estimate_earnings(500, "youtube", camp) == 0.0
    assert learning.estimate_earnings(1500, "youtube", camp) == 0.75
    assert learning.estimate_earnings(50000, "youtube", camp) == 1.0
    assert learning.estimate_earnings(5000, "youtube", None) is None


def test_metrics_and_learning(state):
    pid = seed_pub(state)

    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth2" in str(request.url):
            return httpx.Response(200, json={"access_token": "AT"})
        if "youtubeanalytics" in str(request.url):
            return httpx.Response(200, json={"rows": [[2500, 64.2]]})
        return httpx.Response(200, json={"items": [{"statistics": {"viewCount": "2500", "likeCount": "40"}}]})

    h = learning.make_metrics_handler(state, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    out = asyncio.run(h({"publication_id": pid, "hours": 72}))
    assert out["views"] == 2500 and out["earnings"] == 1.0 and out["learning"]["win"] is True
    with state.sessions() as db:
        m = db.query(PublicationMetric).one()
        assert m.avg_view_pct == 64.2
        row = db.query(StyleGene).filter_by(gene="emojis", value="si", scope="global").one()
        assert row.wins == 2
        assert db.query(StyleGene).filter_by(scope="campaña:1").count() == 2
    assert learning.load_model(state)["n"] == 1


def test_learned_weights_need_samples(state):
    assert learning.learned_weights(state) is None
    m = {"w": [0.0] * 5, "b": 0.0, "n": 0}
    for i in range(40):
        m = learning.update_model(m, [2.0, 0.1, 0.0, 0.0, 0.5], 1 if i % 4 else 0)
        m = learning.update_model(m, [-1.0, 0.1, 0.0, 0.0, 0.2], 0)
    with state.sessions.begin() as db:
        import json
        put_secret(db, state.vault, "app:learning", "model", json.dumps(m))
    w = learning.learned_weights(state)
    assert w and w["gancho"] == max(w.values())


def test_spearman_and_summary(state):
    assert learning.spearman([1, 2, 3, 4, 5], [2, 4, 6, 8, 10]) == 1.0
    assert learning.spearman([1, 2], [1, 2]) is None
    pid = seed_pub(state, views=3000)
    with state.sessions.begin() as db:
        db.add(PublicationMetric(publication_id=pid, hours=24, views=3000, earnings=1.0, at=datetime.now(UTC)))
    s = learning.earnings_summary(state)
    assert s["month_estimated"] == 1.0 and s["by_campaign"]["Kesto"] == 1.0 and len(s["views_daily"]) == 14
    assert "informe semanal" in learning.weekly_report_text(state)


def test_earnings_api(client, state):
    seed_pub(state, views=10)
    r = client.get("/api/earnings").json()
    assert r["published"] == 1 and "thermometer" in r


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="sin FFmpeg")
def test_translate_clip_creates_english_twin(tmp_path, settings):
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from test_clips import FakeTranscriber, make_video
    from fastapi.testclient import TestClient

    from clipforge.api.app import create_app

    class FakeAI:
        text_model = vision_model = "fake"

        async def available(self, model):
            return model == "fake-text"

        async def titles_and_rerank(self, items, language):
            return {}

        async def translate(self, lines, source, target):
            return [f"EN {i} hello world" for i, _ in enumerate(lines)]

    ai = FakeAI()
    ai.text_model = "fake-text"
    app = create_app(settings, start_worker=False, clip_deps={"transcriber": FakeTranscriber(), "ai": ai})
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers["Authorization"] = f"Bearer {settings.session_file.read_text()}"
        make_video(settings.inbox_dir / "v.mp4", 60)
        c.post("/api/sources", json={"file": "v.mp4", "language": "es"})
        st = app.state.cf
        for _ in range(30):
            if not asyncio.run(st.worker.run_once()):
                break
        ready = [x for x in c.get("/api/clips").json() if x["status"] == "ready"]
        assert ready
        st.queue.enqueue("translate_clip", {"clip_id": ready[0]["id"], "target": "en"}, resource="gpu")
        for _ in range(10):
            if not asyncio.run(st.worker.run_once()):
                break
        with st.sessions() as db:
            twin = db.query(Clip).filter(Clip.title.like("EN %")).one()
            assert twin.status == "ready", twin.inspection
            assert twin.score_detail["lang"] == "en" and twin.text.startswith("EN")
