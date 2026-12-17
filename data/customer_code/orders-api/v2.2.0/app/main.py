"""orders-api: takes orders from the shop."""

from fastapi import FastAPI, HTTPException, Request

from app import orders

app = FastAPI(title="orders-api")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/orders")
async def post_order(request: Request):
    body = await request.json() if await request.body() else {}
    try:
        return orders.create_order(body)
    except orders.PaymentsTimeout:
        raise HTTPException(504, "payments timeout") from None
    except orders.PaymentsFailed:
        raise HTTPException(502, "payments failed") from None
