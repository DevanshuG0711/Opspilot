import asyncio
import os

from fastapi import FastAPI, HTTPException

from fake_services.common.telemetry import JsonLogger, Metrics, add_observability

SERVICE = "payments-api"
VERSION = os.getenv("SERVICE_VERSION", "v1.4.2")
FAULT_MODE = os.getenv("FAULT_MODE", "none")  # none | slow | errors
DISK_USED_PERCENT = 97 if FAULT_MODE == "disk_full" else 41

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
        **metrics.snapshot(),
    }


@app.post("/charge")
async def charge():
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
    return {"charge_id": f"ch-{metrics.requests}", "status": "charged"}
