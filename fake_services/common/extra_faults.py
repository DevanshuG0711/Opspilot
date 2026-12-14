"""Extra faults that run NEXT TO the main FAULT_MODE (R2c), written from scratch. Real apps are
never quiet: noise keeps going during a real incident too, and triage must see through it.

EXTRA_FAULTS is a comma-separated list:
  export_timeouts  NOISE: a background uploader logs an ERROR every 3 s; no user request fails
  job_failures     NOISE: a background cleanup job fails every 4 s; no user request fails
  auth_callback    NOT noise: GET /auth/callback fails for 2 of every 3 users signing in -> page
"""

import os
import threading
import time
from collections.abc import Callable

from fastapi import FastAPI, HTTPException

KINDS = {"export_timeouts", "job_failures", "auth_callback"}


def parse_extra_faults(value: str) -> set[str]:
    kinds = {k.strip() for k in value.split(",") if k.strip()}
    if unknown := kinds - KINDS:
        raise ValueError(f"unknown EXTRA_FAULTS {sorted(unknown)}; known: {sorted(KINDS)}")
    return kinds


def every(seconds: float, job: Callable[[], None]) -> None:
    """Run job forever in a background thread (dies with the service)."""

    def loop():
        while True:
            time.sleep(seconds)
            job()

    threading.Thread(target=loop, daemon=True).start()


def add_extra_faults(app: FastAPI, logger, kinds: set[str] | None = None) -> set[str]:
    kinds = parse_extra_faults(os.getenv("EXTRA_FAULTS", "")) if kinds is None else kinds
    if "export_timeouts" in kinds:
        every(
            3,
            lambda: logger.log(
                "ERROR",
                "metrics upload failed: collector did not answer within 10s, will retry",
                error="export_timeout",
            ),
        )
    if "job_failures" in kinds:
        every(
            4,
            lambda: logger.log(
                "ERROR",
                "cleanup job failed: another worker holds the job lock",
                error="job_lock_busy",
            ),
        )
    if "auth_callback" in kinds:
        attempts = {"n": 0}

        @app.get("/auth/callback")
        def auth_callback():
            attempts["n"] += 1
            if attempts["n"] % 3:  # 2 of every 3 sign-ins fail
                logger.log(
                    "ERROR",
                    "sign-in callback failed: login state expired before the provider answered",
                    error="auth_state_expired",
                )
                raise HTTPException(status_code=500, detail="sign-in failed")
            return {"status": "signed in"}

    return kinds
