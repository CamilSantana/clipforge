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


def test_future_jobs_do_not_hide_due_ones(tmp_path):
    """Fallo real del 15-dic: 88 lecturas de vistas a futuro tapaban los trabajos que ya tocaban."""
    q, _ = make_queue(tmp_path)
    for _i in range(30):
        q.enqueue("metrics", resource="net", delay=timedelta(days=7))
    due = q.enqueue("trends_scan", resource="net")
    assert q.claim("net").id == due


def test_long_gpu_job_does_not_delay_uploads(tmp_path):
    q, _ = make_queue(tmp_path)
    worker = Worker(q, tmp_path, min_free_gb=0.001)
    order = []

    async def main():
        uploaded = asyncio.Event()

        async def transcribe(_):
            await asyncio.wait_for(uploaded.wait(), 5)  # solo termina si la subida corre a la vez
            order.append("transcribe")

        async def publish(_):
            order.append("publish")
            uploaded.set()

        worker.register("transcribe", transcribe)
        worker.register("publish", publish)
        q.enqueue("transcribe", resource="gpu")
        q.enqueue("publish", resource="net")
        run = asyncio.create_task(worker.run_forever(idle_seconds=0.01))
        while len(order) < 2:
            await asyncio.sleep(0.01)
        worker.stop()
        await run

    asyncio.run(asyncio.wait_for(main(), 10))
    assert order == ["publish", "transcribe"]


def test_local_ai_waits_for_the_gpu_outside_gpu_jobs(tmp_path):
    """Whisper y Qwen no caben juntos en 8 GB: un brief no puede cargar Qwen mientras se transcribe."""
    import httpx

    from clipforge.clips.llm import LocalAI
    q, _ = make_queue(tmp_path)
    worker = Worker(q, tmp_path, min_free_gb=0.001)
    busy = {"gpu": False}

    def ollama(request):
        assert not busy["gpu"]
        return httpx.Response(200, json={"response": "{}"})

    async def main():
        ai = LocalAI("http://127.0.0.1:1", "m", "v", httpx.AsyncClient(transport=httpx.MockTransport(ollama)))
        done = []

        async def transcribe(_):
            busy["gpu"] = True
            await asyncio.sleep(0.2)
            busy["gpu"] = False
            await ai.extract_brief("x", {})  # desde la GPU no se espera a sí mismo
            done.append(1)

        async def brief(_):
            assert await ai.extract_brief("x", {}) == {}
            done.append(1)

        worker.register("transcribe", transcribe)
        worker.register("cr_briefs", brief)
        q.enqueue("transcribe", resource="gpu")
        q.enqueue("cr_briefs", resource="net")
        run = asyncio.create_task(worker.run_forever(idle_seconds=0.01))
        while len(done) < 2:
            await asyncio.sleep(0.01)
        worker.stop()
        await run

    asyncio.run(asyncio.wait_for(main(), 10))


def test_only_one_download_and_one_campaign_job_at_a_time(tmp_path):
    q, _ = make_queue(tmp_path)
    for kind in ("source_import", "source_import", "campaigns_sync", "cr_briefs"):
        q.enqueue(kind, resource="net")
    last = q.enqueue("publish", resource="net")
    assert {q.claim("net").kind, q.claim("net").kind} == {"source_import", "campaigns_sync"}
    assert q.claim("net").id == last


def test_own_running_jobs_are_not_recovered(tmp_path):
    q, sessions = make_queue(tmp_path)
    job_id = q.enqueue("render")
    q.claim("cpu")
    with sessions.begin() as db:
        db.get(Job, job_id).lease_until = utcnow() - timedelta(hours=3)  # el PC estuvo suspendido
    assert q.recover_stale(alive={job_id}) == 0
    q.renew(job_id)
    assert q.recover_stale() == 0


def test_dead_hook_runs_for_permanent_errors(tmp_path):
    q, sessions = make_queue(tmp_path)
    worker = Worker(q, tmp_path, min_free_gb=0.001)
    seen = []
    worker.on_dead["nada"] = lambda payload, error: seen.append((payload, error))
    job = q.enqueue("nada", {"a": 1})
    asyncio.run(worker.run_once())
    assert seen and seen[0][0] == {"a": 1}
    with sessions() as db:
        assert db.get(Job, job).finished_at is not None


def test_audit_chain_survives_simultaneous_writers(state):
    from concurrent.futures import ThreadPoolExecutor

    from clipforge.audit import record, verify_chain

    def write(i):
        with state.sessions.begin() as db:
            record(db, "hilo", "prueba", n=i)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(write, range(80)))
    with state.sessions() as db:
        assert verify_chain(db) == (True, None)


def test_old_database_gets_new_columns_and_indexes(tmp_path):
    from sqlalchemy import inspect, text

    from clipforge.storage.models import Account
    path = tmp_path / "old.db"
    engine = make_engine(path)
    with engine.begin() as c:
        c.execute(text("DROP INDEX ix_jobs_claim"))
        for col in ("paused", "works_for"):
            c.execute(text(f"ALTER TABLE accounts DROP COLUMN {col}"))
        c.execute(text("INSERT INTO accounts (platform, external_id, handle, language, status, daily_cap, "
                       "min_gap_minutes, autopilot, created_at) VALUES ('youtube','a','@a','en','active',3,180,1,"
                       "'2026-12-01 00:00:00')"))
    engine.dispose()
    engine = make_engine(path)
    assert "ix_jobs_claim" in {i["name"] for i in inspect(engine).get_indexes("jobs")}
    with make_sessionmaker(engine)() as db:
        acc = db.query(Account).one()
        assert acc.works_for == "both" and acc.paused is False
