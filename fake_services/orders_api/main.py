import os

import httpx
from fastapi import FastAPI, HTTPException

from fake_services.common.extra_faults import add_extra_faults
from fake_services.common.telemetry import (
    JsonLogger,
    Metrics,
    add_observability,
    setup_azure_monitor,
)

SERVICE = "orders-api"
VERSION = os.getenv("SERVICE_VERSION", "v2.3.0")
PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://127.0.0.1:8002")
FAULT_MODE = os.getenv("FAULT_MODE", "none")  # none | bad_config | bad_client

logger = JsonLogger(SERVICE, VERSION)
metrics = Metrics()
app = FastAPI(title=SERVICE)
add_observability(app, logger, metrics)
add_extra_faults(app, logger)  # EXTRA_FAULTS: noise next to the main fault (R2c)
setup_azure_monitor(app, SERVICE, VERSION, gauges={})


@app.get("/health")
def health():
    return {"status": "ok", "service": SERVICE, "version": VERSION}


@app.get("/metrics")
def get_metrics():
    return {"service": SERVICE, "version": VERSION, **metrics.snapshot()}


@app.post("/orders")
def create_order():
    try:
        # bad_client: the new payments client sends cents under a field payments-api doesn't know
        payload = {"amount_cents": 4999} if FAULT_MODE == "bad_client" else {"amount": 49.99}
        resp = httpx.post(f"{PAYMENTS_URL}/charge", json=payload, timeout=1.5)
        resp.raise_for_status()
    except httpx.TimeoutException:
        logger.log("ERROR", "payments call timed out", dependency="payments-api")
        raise HTTPException(status_code=504, detail="payments timeout")
    except httpx.HTTPError as exc:
        logger.log("ERROR", "payments call failed", dependency="payments-api", error=str(exc))
        raise HTTPException(status_code=502, detail="payments failed")
    if FAULT_MODE == "bad_config":  # v2.3.0 reads orders through a cache that was never configured
        logger.log(
            "ERROR",
            "order cache misconfigured: ORDER_CACHE_URL is not set",
            error="config_missing",
        )
        raise HTTPException(status_code=500, detail="internal error")
    return {"order_id": f"ord-{metrics.requests}", "status": "created"}
