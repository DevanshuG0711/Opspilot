import asyncio
import os

from fastapi import FastAPI, HTTPException, Request

from fake_services.common.telemetry import JsonLogger, Metrics, add_observability

SERVICE = "payments-api"
VERSION = os.getenv("SERVICE_VERSION", "v1.4.2")
FAULT_MODE = os.getenv(
    "FAULT_MODE", "none"
)  # none | slow | errors | disk_full | memory_leak | gateway_down
DISK_USED_PERCENT = 97 if FAULT_MODE == "disk_full" else 41


def memory_used_percent() -> int:
    """Normal: flat. memory_leak: climbs with every request until it hits the ceiling."""
    return min(99, 85 + metrics.requests) if FAULT_MODE == "memory_leak" else 38


logger = JsonLogger(SERVICE, VERSION)
metrics = Metrics()
app = FastAPI(title=SERVICE)
add_observability(app, logger, metrics)


@app.get("/health")
def health():
    return {"status": "ok", "service": SERVICE, "version": VERSION}


@app.get("/metrics")
def get_metrics():
    return {
        "service": SERVICE,
        "version": VERSION,
        "disk_used_percent": DISK_USED_PERCENT,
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
    if FAULT_MODE == "errors":
        logger.log("ERROR", "database connection pool exhausted", error="db_pool_exhausted")
        raise HTTPException(status_code=500, detail="internal error")
    if FAULT_MODE == "disk_full":
        logger.log(
            "ERROR",
            "cannot write receipt: no space left on device",
            error="disk_full",
            disk_used_percent=DISK_USED_PERCENT,
        )
        raise HTTPException(status_code=500, detail="internal error")
    if FAULT_MODE == "memory_leak":
        used = memory_used_percent()
        logger.log("WARN", "high memory usage", memory_used_percent=used)
        if metrics.requests % 3 == 2:  # roughly every third request the worker dies
            logger.log(
                "ERROR",
                "worker ran out of memory and was restarted",
                error="out_of_memory",
                memory_used_percent=used,
            )
            raise HTTPException(status_code=503, detail="worker restarting")
    return {"charge_id": f"ch-{metrics.requests}", "status": "charged"}
