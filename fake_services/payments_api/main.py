import asyncio
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request

from fake_services.common.extra_faults import add_extra_faults
from fake_services.common.telemetry import (
    JsonLogger,
    Metrics,
    add_observability,
    setup_azure_monitor,
)

SERVICE = "payments-api"
VERSION = os.getenv("SERVICE_VERSION", "v1.4.2")
FAULT_MODE = os.getenv(
    "FAULT_MODE", "none"
)  # none | slow | errors | disk_full | memory_leak | gateway_down
# errors: every ERROR_EVERY-th charge fails (1 = all). R7a: a pool that is too small runs dry
# only in bursts, so a bad deploy can fail a few percent of requests: below normal paging.
ERROR_EVERY = max(1, int(os.getenv("ERROR_EVERY", "1")))
_charges = 0
# The local platform keeps disk usage in a file, so it survives restarts like a real disk.
DISK_FILE = os.getenv("DISK_FILE", "")
OOM_AT_PERCENT = 95


def disk_used_percent() -> int:
    if DISK_FILE and Path(DISK_FILE).exists():
        return int(Path(DISK_FILE).read_text(encoding="utf-8").strip())
    return 97 if FAULT_MODE == "disk_full" else 41


def memory_used_percent() -> int:
    """Normal: flat. memory_leak: climbs with every request since start (a restart resets it)."""
    return min(99, 85 + metrics.requests) if FAULT_MODE == "memory_leak" else 38


logger = JsonLogger(SERVICE, VERSION)
metrics = Metrics()
app = FastAPI(title=SERVICE)
add_observability(app, logger, metrics)
add_extra_faults(app, logger)  # EXTRA_FAULTS: noise next to the main fault (R2c)
setup_azure_monitor(
    app,
    SERVICE,
    VERSION,
    gauges={"memory_used_percent": memory_used_percent, "disk_used_percent": disk_used_percent},
)


@app.get("/health")
def health():
    return {"status": "ok", "service": SERVICE, "version": VERSION}


@app.get("/metrics")
def get_metrics():
    return {
        "service": SERVICE,
        "version": VERSION,
        "disk_used_percent": disk_used_percent(),
        "memory_used_percent": memory_used_percent(),
        **metrics.snapshot(),
    }


@app.post("/charge")
async def charge(request: Request):
    body = await request.json() if await request.body() else {}
    if body and "amount" not in body:  # a caller sent a request in a format we do not know
        unknown = ", ".join(sorted(body))
        logger.log(
            "ERROR",
            f"invalid charge request: unknown field '{unknown}', expected 'amount'",
            error="invalid_request",
        )
        raise HTTPException(status_code=400, detail="invalid charge request")
    if FAULT_MODE == "gateway_down":  # the external card gateway (not ours) is unreachable
        logger.log(
            "ERROR",
            "card gateway unreachable: connection refused (cards.gateway.example:443)",
            error="gateway_unavailable",
        )
        raise HTTPException(status_code=503, detail="card gateway unavailable")
    if FAULT_MODE == "slow":
        await asyncio.sleep(2.5)
    global _charges
    _charges += 1
    if FAULT_MODE == "errors" and _charges % ERROR_EVERY == 0:
        logger.log("ERROR", "database connection pool exhausted", error="db_pool_exhausted")
        raise HTTPException(status_code=500, detail="internal error")
    disk = disk_used_percent()
    if disk >= 95:
        logger.log(
            "ERROR",
            "cannot write receipt: no space left on device",
            error="disk_full",
            disk_used_percent=disk,
        )
        raise HTTPException(status_code=500, detail="internal error")
    if FAULT_MODE == "memory_leak":
        used = memory_used_percent()
        logger.log("WARN", "high memory usage", memory_used_percent=used)
        # once memory is nearly full, roughly every third request the worker dies
        if used >= OOM_AT_PERCENT and metrics.requests % 3 == 2:
            logger.log(
                "ERROR",
                "worker ran out of memory and was restarted",
                error="out_of_memory",
                memory_used_percent=used,
            )
            raise HTTPException(status_code=503, detail="worker restarting")
    return {"charge_id": f"ch-{metrics.requests}", "status": "charged"}
