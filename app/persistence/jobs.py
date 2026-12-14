"""A job queue inside Postgres (R3a): the watcher and the API put work in, workers take it out.

Why Postgres and not a separate queue product: one less system to run, and a job can be queued
in the same database as the data it is about. The key line is `FOR UPDATE SKIP LOCKED`: a worker
locks the job it takes, and other workers skip locked rows instead of waiting for them, so two
workers never take the same job.
"""

from datetime import timedelta
from typing import Protocol

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from app.persistence.db import Connect

STALE_AFTER = timedelta(minutes=15)  # a job "running" longer than this lost its worker


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=30 * 2 ** (attempts - 1))  # 30 s, 60 s, 120 s ...


class Job(BaseModel):
    id: int
    kind: str  # investigate | notify | resume
    payload: dict
    attempts: int  # including the current one
    max_attempts: int


class JobQueue(Protocol):
    def enqueue(
        self, kind: str, payload: dict, dedup_key: str | None = None, max_attempts: int = 3
    ) -> int | None: ...  # None: that dedup_key was queued before (never twice)

    def claim(self, worker: str) -> Job | None: ...

    def complete(self, job: Job) -> None: ...

    def fail(self, job: Job, error: str, retry: bool = True) -> None: ...

    def find(self, dedup_key: str) -> dict | None: ...


SCHEMA = """create table if not exists jobs (
    id bigserial primary key,
    kind text not null,
    payload jsonb not null,
    dedup_key text unique,  -- the same work can never be queued twice
    status text not null default 'queued',  -- queued | running | done | failed
    attempts int not null default 0,
    max_attempts int not null default 3,
    run_after timestamptz not null default now(),  -- retry later (backoff)
    locked_at timestamptz,
    locked_by text,
    last_error text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
)"""

ENQUEUE = """insert into jobs (kind, payload, dedup_key, max_attempts) values (%s, %s, %s, %s)
on conflict (dedup_key) do nothing
returning id"""

GIVE_UP_ON_DEAD = """update jobs set status = 'failed', updated_at = now(),
    last_error = 'its worker stopped answering too many times'
where status = 'running' and locked_at < now() - %s and attempts >= max_attempts"""

# Take the oldest job that is due, or one whose worker died (stale), and mark it running, in
# one statement. SKIP LOCKED: rows another worker is taking right now are skipped, not waited on.
CLAIM = """update jobs
set status = 'running', attempts = attempts + 1, locked_at = now(), locked_by = %s,
    updated_at = now()
where id = (
    select id from jobs
    where (status = 'queued' and run_after <= now())
       or (status = 'running' and locked_at < now() - %s)
    order by id
    for update skip locked
    limit 1
)
returning id, kind, payload, attempts, max_attempts"""


class PostgresJobQueue:
    def __init__(self, connect: Connect, stale_after: timedelta = STALE_AFTER):
        self.connect = connect
        self.stale_after = stale_after
        with connect() as conn, conn.transaction():
            conn.execute(SCHEMA)

    def enqueue(
        self, kind: str, payload: dict, dedup_key: str | None = None, max_attempts: int = 3
    ) -> int | None:
        with self.connect() as conn, conn.transaction():
            row = conn.execute(ENQUEUE, (kind, Jsonb(payload), dedup_key, max_attempts)).fetchone()
        return row[0] if row else None

    def claim(self, worker: str) -> Job | None:
        with self.connect() as conn, conn.transaction():
            conn.execute(GIVE_UP_ON_DEAD, (self.stale_after,))
            row = conn.execute(CLAIM, (worker, self.stale_after)).fetchone()
        if row is None:
            return None
        return Job(id=row[0], kind=row[1], payload=row[2], attempts=row[3], max_attempts=row[4])

    def complete(self, job: Job) -> None:
        with self.connect() as conn, conn.transaction():
            conn.execute(
                "update jobs set status = 'done', locked_at = null, updated_at = now() "
                "where id = %s",
                (job.id,),
            )

    def fail(self, job: Job, error: str, retry: bool = True) -> None:
        final = not retry or job.attempts >= job.max_attempts
        with self.connect() as conn, conn.transaction():
            conn.execute(
                "update jobs set status = %s, run_after = now() + %s, last_error = %s, "
                "locked_at = null, updated_at = now() where id = %s",
                ("failed" if final else "queued", backoff(job.attempts), error[:500], job.id),
            )

    def find(self, dedup_key: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                "select id, kind, status, attempts, last_error from jobs where dedup_key = %s",
                (dedup_key,),
            ).fetchone()
        keys = ("id", "kind", "status", "attempts", "last_error")
        return dict(zip(keys, row, strict=True)) if row else None


class InMemoryJobQueue:
    """Same contract for tests (one process, no locking needed)."""

    def __init__(self):
        self.jobs: list[dict] = []

    def enqueue(self, kind, payload, dedup_key=None, max_attempts=3):
        if dedup_key and any(j["dedup_key"] == dedup_key for j in self.jobs):
            return None
        job = {
            "id": len(self.jobs) + 1,
            "kind": kind,
            "payload": payload,
            "dedup_key": dedup_key,
            "status": "queued",
            "attempts": 0,
            "max_attempts": max_attempts,
            "last_error": None,
        }
        self.jobs.append(job)
        return job["id"]

    def claim(self, worker):
        queued = [j for j in self.jobs if j["status"] == "queued"]
        if not queued:
            return None
        j = min(queued, key=lambda j: (j["attempts"], j["id"]))  # retries wait behind new work
        j["status"], j["attempts"] = "running", j["attempts"] + 1
        return Job(**{k: j[k] for k in Job.model_fields})

    def _job(self, job_id):
        return next(j for j in self.jobs if j["id"] == job_id)

    def complete(self, job):
        self._job(job.id)["status"] = "done"

    def fail(self, job, error, retry=True):
        j = self._job(job.id)
        final = not retry or job.attempts >= job.max_attempts
        j["status"], j["last_error"] = ("failed" if final else "queued"), error

    def find(self, dedup_key):
        found = [j for j in self.jobs if j["dedup_key"] == dedup_key]
        keys = ("id", "kind", "status", "attempts", "last_error")
        return {k: found[0][k] for k in keys} if found else None
