"""payments-api: charges cards for orders-api."""

from fastapi import FastAPI, HTTPException, Request

from app import charges, db, gateway, receipts
from app.monitoring import start_memory_watch

app = FastAPI(title="payments-api")
start_memory_watch()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/charge")
async def charge(request: Request):
    body = await request.json() if await request.body() else {}
    try:
        return charges.handle_charge(body, request.headers.get("Idempotency-Key"))
    except charges.InvalidRequest:
        raise HTTPException(400, "invalid charge request") from None
    except db.PoolExhausted:
        raise HTTPException(500, "internal error") from None
    except gateway.GatewayUnavailable:
        raise HTTPException(503, "card gateway unavailable") from None
    except receipts.DiskFull:
        raise HTTPException(500, "internal error") from None
