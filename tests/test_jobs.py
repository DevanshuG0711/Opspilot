import uuid
from datetime import timedelta

import psycopg
import pytest

from app.persistence.db import single
from app.persistence.jobs import InMemoryJobQueue, PostgresJobQueue
from app.worker.runner import run_one

LOCAL_DB = "postgresql://opspilot:opspilot@127.0.0.1:5432/opspilot"  # compose.yaml


@pytest.fixture
def connect():
    """Real Postgres, inside a throwaway schema (dropped at the end). Returns a function that
    opens a NEW connection, like a separate worker process would."""
    try:
        admin = psycopg.connect(LOCAL_DB, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("local Postgres is not running (docker compose up -d --wait)")
    schema = f"test_{uuid.uuid4().hex[:8]}"  # made here, never from input
    admin.execute(f"create schema {schema}")
    opened = []

    def new_connection(**options):
        conn = psycopg.connect(LOCAL_DB, autocommit=True, options=f"-c search_path={schema}")
        for name, value in options.items():
            conn.execute(f"set {name} = {int(value)}")
        opened.append(conn)
        return conn

    yield new_connection
    for conn in opened:
        conn.close()
    admin.execute(f"drop schema {schema} cascade")
    admin.close()


def queue(connect, **kw):
    return PostgresJobQueue(single(connect()), **kw)


def test_a_job_is_taken_once_and_completed(connect):
    q = queue(connect)
    job_id = q.enqueue("investigate", {"incident_id": "inc-1"})
    job = q.claim("w1")
    assert (job.id, job.kind, job.payload, job.attempts) == (
        job_id,
        "investigate",
        {"incident_id": "inc-1"},
        1,
    )
    assert q.claim("w2") is None  # already running
    q.complete(job)
    assert q.claim("w2") is None


def test_the_same_work_is_never_queued_twice(connect):
    q = queue(connect)
    assert q.enqueue("notify", {"incident_id": "inc-1"}, dedup_key="notify:inc-1") is not None
    assert q.enqueue("notify", {"incident_id": "inc-1"}, dedup_key="notify:inc-1") is None
    assert q.find("notify:inc-1")["status"] == "queued"


def test_two_workers_take_different_jobs(connect):
    first, second = queue(connect), queue(connect)
    first.enqueue("a", {})
    first.enqueue("b", {})
    assert {first.claim("w1").kind, second.claim("w2").kind} == {"a", "b"}


def test_a_locked_job_is_skipped_not_waited_for(connect):
    q = queue(connect)
    job_id = q.enqueue("investigate", {})
    holder = connect()
    with holder.transaction():
        holder.execute(
            "select id from jobs where id = %s for update", (job_id,)
        )  # worker A, mid-claim
        # worker B must not block on A's lock (a timeout makes a regression fail, not hang)
        other = PostgresJobQueue(single(connect(statement_timeout=3000)))
        assert other.claim("w2") is None
    assert q.claim("w1").id == job_id  # lock released: now it can be taken


def test_a_failed_job_waits_then_retries_then_gives_up(connect):
    q = queue(connect)
    q.enqueue("investigate", {}, max_attempts=2)
    job = q.claim("w1")
    q.fail(job, "LLM timeout")
    assert q.claim("w1") is None  # backoff: not due for 30 s
    conn = connect()
    conn.execute("update jobs set run_after = now()")  # pretend 30 s passed
    retry = q.claim("w1")
    assert retry.attempts == 2
    q.fail(retry, "LLM timeout again")
    conn.execute("update jobs set run_after = now()")
    assert q.claim("w1") is None  # 2 of 2 attempts used: failed for good
    status, error = conn.execute("select status, last_error from jobs").fetchone()
    assert (status, error) == ("failed", "LLM timeout again")


def test_a_job_whose_worker_died_is_taken_over(connect):
    q = queue(connect, stale_after=timedelta(minutes=15))
    q.enqueue("investigate", {})
    q.claim("w1")  # w1 dies here, the job stays "running"
    connect().execute("update jobs set locked_at = now() - interval '20 minutes'")
    job = q.claim("w2")
    assert job.attempts == 2


def test_runner_records_success_retry_and_unknown_kinds():
    q = InMemoryJobQueue()
    q.enqueue("ok", {})
    q.enqueue("boom", {})
    q.enqueue("mystery", {})

    def boom(_payload):
        raise RuntimeError("LLM down")

    handlers = {"ok": lambda payload: None, "boom": boom}
    for _ in range(3):
        run_one(q, handlers, "w1")
    status = {j["kind"]: (j["status"], j["last_error"]) for j in q.jobs}
    assert status["ok"] == ("done", None)
    assert status["boom"] == ("queued", "RuntimeError: LLM down")  # will be retried
    assert status["mystery"][0] == "failed"  # retrying cannot help
    assert run_one(InMemoryJobQueue(), handlers, "w1") is None
