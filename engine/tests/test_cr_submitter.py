import asyncio
from datetime import UTC, datetime, timedelta

from clipforge.campaigns import cr_submitter as cr
from clipforge.storage.models import Account, Campaign, Publication


def test_hosts_and_window_and_captcha():
    assert cr.host_allowed("https://contentrewards.com/c/x") and cr.host_allowed("https://whop.com/login")
    assert cr.host_allowed("https://api.whop.com/x")
    assert not cr.host_allowed("https://evil.com/?whop.com") and not cr.host_allowed("https://whop.com.evil.io")
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    assert cr.within_window(now - timedelta(minutes=29), now)
    assert not cr.within_window(now - timedelta(minutes=31), now)
    assert cr.looks_like_captcha("Please verify you are human", [])
    assert cr.looks_like_captcha("", ["https://challenges.cloudflare.com/turnstile"])
    assert not cr.looks_like_captcha("Submit your post", ["https://contentrewards.com"])
    assert cr.render("{post_url}!", {"post_url": "https://y.t/1"}) == "https://y.t/1!"


def test_steps_file_overrides_defaults(tmp_path):
    assert cr.load_steps(tmp_path) == cr.DEFAULT_STEPS
    cr.steps_path(tmp_path).write_text('[{"action": "goto", "url": "{campaign_url}"}]', encoding="utf-8")
    assert cr.load_steps(tmp_path)[0]["action"] == "goto"
    cr.steps_path(tmp_path).write_text("no json", encoding="utf-8")
    assert cr.load_steps(tmp_path) == cr.DEFAULT_STEPS


def _seed(state, *, joined=True, source="contentrewards", n=1):
    with state.sessions.begin() as db:
        acc = Account(platform="youtube", external_id=f"yt{n}", handle="c")
        camp = Campaign(source=source, external_id=f"exp_{n}", name="CR", platforms=["youtube"], joined=joined,
                        url="https://contentrewards.com/c/campaigns/exp_1")
        db.add_all([acc, camp])
        db.flush()
        pub = Publication(account_id=acc.id, title="t", video_path="x", status="simulated", url="https://youtu.be/x",
                          campaign_id=camp.id, published_at=datetime.now(UTC))
        db.add(pub)
        db.flush()
        return pub.id


def test_handler_simulates_in_dry_run_and_skips_others(state):
    pid = _seed(state)
    out = asyncio.run(cr.make_cr_handler(state)({"publication_id": pid}))
    assert out == {"simulated": True}
    with state.sessions() as db:
        assert db.get(Publication, pid).cr_status == "ensayo"
    pid2 = _seed(state, joined=False, n=2)
    assert "skipped" in asyncio.run(cr.make_cr_handler(state)({"publication_id": pid2}))


def test_explore_endpoint_validates_host(client):
    r = client.post("/api/cr/explore", json={"url": "https://evil.com/"})
    assert r.status_code == 400


def test_consent_endpoint_and_flag(client, state):
    from clipforge.campaigns import cr_submitter as cr
    assert cr.consent_given(state) is False
    r = client.post("/api/cr/consent", json={"accept_requirements": True})
    assert r.status_code == 200 and r.json()["accept_requirements"] is True
    assert cr.consent_given(state) is True
    assert any(s.get("consent") for s in cr.DEFAULT_STEPS if s["action"] == "check")


def test_close_closes_browser_and_releases_lock():
    import asyncio

    from clipforge.campaigns import cr_submitter as cr

    calls = []

    class _C:
        async def close(self):
            calls.append("ctx")

    class _P:
        async def stop(self):
            calls.append("pw")

    async def run():
        await cr._PROFILE_LOCK.acquire()
        await cr._close(_P(), _C())
        assert not cr._PROFILE_LOCK.locked()

    asyncio.run(run())
    assert calls == ["ctx", "pw"]
