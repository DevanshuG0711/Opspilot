import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request

LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))  # the scenario recorder points this at a temp folder


class JsonLogger:
    """Writes one JSON object per line to a file and to the terminal."""

    def __init__(self, service: str, version: str):
        self.service = service
        self.version = version
        LOG_DIR.mkdir(exist_ok=True)
        self.path = LOG_DIR / f"{service}.jsonl"

    def log(self, level: str, message: str, **fields):
        record = {
            "ts": datetime.now(UTC).isoformat(),
            "level": level,
            "service": self.service,
            "version": self.version,
            "message": message,
            **fields,
        }
        line = json.dumps(record)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        print(line, file=sys.stdout, flush=True)


class Metrics:
    """Tiny in-memory counters, enough to look like real service metrics."""

    def __init__(self):
        self.requests = 0
        self.errors = 0
        self.total_latency_ms = 0.0

    def record(self, status: int, latency_ms: float):
        self.requests += 1
        self.total_latency_ms += latency_ms
        if status >= 500:
            self.errors += 1

    def snapshot(self) -> dict:
        avg = self.total_latency_ms / self.requests if self.requests else 0.0
        return {
            "requests": self.requests,
            "errors": self.errors,
            "avg_latency_ms": round(avg, 1),
        }


def add_observability(app: FastAPI, logger: JsonLogger, metrics: Metrics) -> None:
    """Attach request logging + metrics to any FastAPI app."""

    @app.middleware("http")
    async def observe(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        latency_ms = (time.perf_counter() - start) * 1000
        metrics.record(response.status_code, latency_ms)
        level = "ERROR" if response.status_code >= 500 else "INFO"
        logger.log(
            level,
            "request handled",
            path=request.url.path,
            method=request.method,
            status=response.status_code,
            latency_ms=round(latency_ms, 1),
        )
        return response
