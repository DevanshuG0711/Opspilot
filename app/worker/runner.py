"""The worker's loop body (R3a): take one job, run its handler, record the outcome.

Handlers are plain functions chosen by the composition root (scripts/worker.py), so this layer
knows nothing about LLMs, Azure or email.
"""

from collections.abc import Callable

from app.persistence.jobs import Job, JobQueue

Handler = Callable[[dict], None]


class UnknownJob(Exception):
    pass


def run_one(
    queue: JobQueue,
    handlers: dict[str, Handler],
    worker: str,
    on_give_up: Callable[[Job, str], None] | None = None,
) -> Job | None:
    """Returns the job it ran, or None when the queue had nothing due. `on_give_up` hears about a
    job that failed for the last time (e.g. so a human still gets told)."""
    job = queue.claim(worker)
    if job is None:
        return None
    try:
        handler = handlers.get(job.kind)
        if handler is None:
            raise UnknownJob(f"no handler for job kind {job.kind!r}")
        handler(job.payload)
    except UnknownJob as exc:
        error, final = str(exc), True
        queue.fail(job, error, retry=False)  # retrying cannot help
    # on purpose: any failure is recorded on the job and retried with backoff, never lost
    except Exception as exc:  # noqa: BLE001
        error, final = f"{type(exc).__name__}: {exc}", job.attempts >= job.max_attempts
        queue.fail(job, error)
    else:
        queue.complete(job)
        return job
    if final and on_give_up:
        on_give_up(job, error)
    return job
