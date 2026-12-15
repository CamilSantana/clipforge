import os
import time
from datetime import UTC, datetime, timedelta

from clipforge import cleanup
from clipforge.storage.models import Account, Campaign, Clip, Publication, SourceVideo


def _file(p, data=b"x" * 1000):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def test_cleanup_policy(state, tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup, "free_gb", lambda _p: 500.0)
    media = state.settings.media_dir
    now = datetime.now(UTC)
    old = now - timedelta(days=5)
    with state.sessions.begin() as db:
        camp = Campaign(name="c", source="manual", external_id="c", status="active")
        gone = Campaign(name="g", source="manual", external_id="g", status="ended")
        db.add_all([camp, gone]); db.flush()
        acc = Account(platform="youtube", external_id="x", handle="@x")
        db.add(acc); db.flush()
        s_done = SourceVideo(kind="file", origin="a", campaign_id=camp.id, status="analyzed", created_at=old,
                             path=str(_file(media / "sources" / "a.mp4")))
        s_busy = SourceVideo(kind="file", origin="b", campaign_id=camp.id, status="transcribed", created_at=old,
                             path=str(_file(media / "sources" / "b.mp4")))
        s_new = SourceVideo(kind="file", origin="c", campaign_id=camp.id, status="analyzed", created_at=now,
                            path=str(_file(media / "sources" / "c.mp4")))
        db.add_all([s_done, s_busy, s_new]); db.flush()
        mk = lambda st, src, created: Clip(source_id=src.id, start=0, end=1, status=st, created_at=created)  # noqa: E731
        c_disc = mk("discarded", s_new, old)
        c_pub = mk("published", s_new, old)
        c_pub_recent = mk("published", s_new, old)
        c_ready = mk("ready", s_new, now)
        c_ready_pending = mk("ready", s_new, old - timedelta(days=30))
        c_render = mk("rendering", s_done, old)
        db.add_all([c_disc, c_pub, c_pub_recent, c_ready, c_ready_pending, c_render]); db.flush()
        for c in (c_disc, c_pub, c_pub_recent, c_ready, c_ready_pending, c_render):
            c.video_path = str(_file(media / "clips" / f"clip-{c.id}.mp4"))
            _file(media / "clips" / f"clip-{c.id}.en.mp4")
        db.add(Publication(account_id=acc.id, title="t", video_path="v", status="published",
                           clip_id=c_pub.id, published_at=old))
        db.add(Publication(account_id=acc.id, title="t", video_path="v", status="published",
                           clip_id=c_pub_recent.id, published_at=now))
        db.add(Publication(account_id=acc.id, title="t", video_path="v", status="pending",
                           clip_id=c_ready_pending.id))
        ids = {k: v.id for k, v in dict(disc=c_disc, pub=c_pub, pubr=c_pub_recent, ready=c_ready,
                                         readyp=c_ready_pending, render=c_render).items()}
    tj = _file(media / "sources" / "c.transcript.json")
    os.utime(tj, (time.time() - 5 * 86400,) * 2)
    orphan = _file(media / "clips" / "leftover.mp4")
    os.utime(orphan, (time.time() - 5 * 86400,) * 2)
    tmp = tmp_path / "tmp"
    stale = _file(tmp / "cf-render-abc" / "x.mp4")
    os.utime(stale.parent, (time.time() - 3 * 86400,) * 2)

    rep = cleanup.run_cleanup(state, now, tmp_dir=tmp)

    exists = lambda cid: (media / "clips" / f"clip-{cid}.mp4").exists()  # noqa: E731
    assert not exists(ids["disc"]) and not (media / "clips" / f"clip-{ids['disc']}.en.mp4").exists()
    assert not exists(ids["pub"])
    assert exists(ids["pubr"])          # publicado hace poco: se guarda
    assert exists(ids["ready"])          # listo y reciente
    assert exists(ids["readyp"])         # tiene publicación pendiente
    assert exists(ids["render"])         # en proceso
    assert (media / "sources" / "b.mp4").exists()   # aún transcribiendo
    assert (media / "sources" / "c.mp4").exists()   # recién cortado
    assert (media / "sources" / "a.mp4").exists()   # su clip se está renderizando
    assert tj.exists()                   # la transcripción de una fuente guardada no es un suelto
    assert not orphan.exists()
    assert not stale.parent.exists()
    assert rep.files >= 5 and not rep.tight


def test_tight_mode_when_disk_low(state, monkeypatch):
    monkeypatch.setattr(cleanup, "free_gb", lambda _p: 5.0)
    rep = cleanup.run_cleanup(state)
    assert rep.tight
