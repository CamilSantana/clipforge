import asyncio
from datetime import timedelta

from clipforge.jobs.queue import JobQueue, backoff
from clipforge.jobs.worker import PermanentError, Worker
from clipforge.storage.db import make_engine, make_sessionmaker
from clipforge.storage.models import Job, utcnow


def make_queue(tmp_path):
    sessions = make_sessionmaker(make_engine(tmp_path / "q.db"))
    return JobQueue(sessions), sessions


def test_gpu_jobs_run_one_at_a_time(tmp_path):
    q, _ = make_queue(tmp_path)
    q.enqueue("whisper", resource="gpu")
    q.enqueue("render_check", resource="gpu")
    assert q.claim("gpu") is not None
    assert q.claim("gpu") is None


def test_failed_job_retries_with_backoff_then_dies(tmp_path):
    q, sessions = make_queue(tmp_path)
    job_id = q.enqueue("x", max_attempts=2)
    q.claim("cpu")
    assert q.fail(job_id, "boom") == "queued"
    with sessions() as db:
        assert db.get(Job, job_id).run_after.replace(tzinfo=None) > utcnow().replace(tzinfo=None)
    with sessions.begin() as db:
        db.get(Job, job_id).run_after = utcnow() - timedelta(seconds=1)
    q.claim("cpu")
    assert q.fail(job_id, "boom") == "dead"
    assert backoff(1) == timedelta(seconds=30) and backoff(20) == timedelta(hours=1)


def test_stale_running_jobs_are_recovered_after_crash(tmp_path):
    q, sessions = make_queue(tmp_path)
    job_id = q.enqueue("render")
    q.claim("cpu")
    with sessions.begin() as db:
        db.get(Job, job_id).lease_until = utcnow() - timedelta(minutes=1)
    assert q.recover_stale() == 1
    assert q.claim("cpu").id == job_id


def test_worker_runs_handler_and_marks_permanent_errors_dead(tmp_path):
    q, sessions = make_queue(tmp_path)
    worker = Worker(q, tmp_path, min_free_gb=0.001)

    async def ok(payload):
        return {"echo": payload["n"]}

    async def bad(payload):
        raise PermanentError("video inválido")

    worker.register("ok", ok)
    worker.register("bad", bad)
    a = q.enqueue("ok", {"n": 7})
    b = q.enqueue("bad", resource="net")
    asyncio.run(worker.run_once())
    with sessions() as db:
        assert db.get(Job, a).status == "done" and db.get(Job, a).result == {"echo": 7}
        assert db.get(Job, b).status == "dead"


def test_paused_worker_does_nothing(tmp_path):
    q, _ = make_queue(tmp_path)
    worker = Worker(q, tmp_path, min_free_gb=0.001)
    worker.paused = True
    q.enqueue("ok")
    assert asyncio.run(worker.run_once()) == 0


def test_fixed_failures_do_not_alert(state):
    from clipforge.storage.models import Job
    with state.sessions.begin() as db:
        db.add(Job(kind="cr_briefs", status="dead", last_error="viejo"))
        db.add(Job(kind="cr_briefs", status="done"))
        db.add(Job(kind="transcribe", status="dead", last_error="sigue"))
    assert state.queue.stats()["dead"] == 1
    assert [j.kind for j in state.queue.open_failures()] == ["transcribe"]


def test_old_failures_do_not_alert(state):
    from datetime import UTC, datetime, timedelta
    from clipforge.storage.models import Job
    with state.sessions.begin() as db:
        old = datetime.now(UTC) - timedelta(days=4)
        db.add(Job(kind="source_import", payload={}, resource="net", status="dead", attempts=1,
                   created_at=old, finished_at=old, run_after=old, last_error="viejo"))
        db.add(Job(kind="render", payload={}, resource="cpu", status="dead", attempts=1, last_error="nuevo"))
    fails = state.queue.open_failures()
    assert [j.last_error for j in fails] == ["nuevo"]
