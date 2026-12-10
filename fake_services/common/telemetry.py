import json
import logging
import os
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request

LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))  # the scenario recorder points this at a temp folder
# Names Python's logging keeps for itself: a field with one of these names would crash .log()
RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


class JsonLogger:
    """Writes one JSON object per line to a file and to the terminal, and (when App Insights is
    configured) sends the same line through Python logging to App Insights as a trace."""

    def __init__(self, service: str, version: str):
        self.service = service
        self.version = version
        LOG_DIR.mkdir(exist_ok=True)
        self.path = LOG_DIR / f"{service}.jsonl"
        self.py_logger = logging.getLogger(f"fake_services.{service}")
        self.py_logger.setLevel(logging.INFO)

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
        extra = {(f"field_{k}" if k in RESERVED else k): v for k, v in fields.items()}
        self.py_logger.log(logging.getLevelName(level), message, extra=extra)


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


def setup_azure_monitor(
    app: FastAPI, service: str, version: str, gauges: dict[str, Callable[[], float]]
) -> bool:
    """Send requests, dependencies, logs and metrics to App Insights. Off when no connection
    string is set (tests, offline work): then nothing changes and nothing is sent."""
    connection_string = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "")
    if not connection_string:
        return False
    from azure.monitor.opentelemetry import configure_azure_monitor
    from opentelemetry import metrics as otel_metrics
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.metrics import Observation
    from opentelemetry.sdk.resources import Resource

    configure_azure_monitor(
        connection_string=connection_string,
        # service.name becomes cloud_RoleName in App Insights: how we tell services apart
        resource=Resource.create({"service.name": service, "service.version": version}),
        logger_name="fake_services",  # JsonLogger lines -> App Insights traces
        enable_live_metrics=False,
        # keep every request: by default the SDK keeps only ~5 spans per second (sampling)
        sampling_ratio=1.0,
        instrumentation_options={"fastapi": {"enabled": False}},  # instrumented below instead
    )
    # requests; exclude_spans: no extra "http send/receive" rows inside every request (noise, cost)
    FastAPIInstrumentor.instrument_app(
        app, excluded_urls="health,metrics", exclude_spans=["receive", "send"]
    )
    HTTPXClientInstrumentor().instrument()  # orders -> payments calls become dependencies
    meter = otel_metrics.get_meter(service)
    for name, read in gauges.items():
        meter.create_observable_gauge(
            name, callbacks=[lambda _options, read=read: [Observation(read())]]
        )
    return True
