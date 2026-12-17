"""POST /orders: charge the customer through payments-api, then store the order."""

import logging
import uuid

import httpx

from app import order_cache, orders_db, payments_client

log = logging.getLogger("orders-api")


class PaymentsTimeout(Exception):
    pass


class PaymentsFailed(Exception):
    pass


def create_order(body: dict) -> dict:
    order_id = f"ord-{uuid.uuid4().hex[:10]}"
    try:
        charge = payments_client.charge(float(body.get("total", 0)), idempotency_key=order_id)
    except httpx.TimeoutException:
        log.error("payments call timed out", extra={"dependency": "payments-api"})
        raise PaymentsTimeout() from None
    except httpx.HTTPError as exc:
        log.error("payments call failed", extra={"dependency": "payments-api", "error": str(exc)})
        raise PaymentsFailed() from exc
    order = {
        "order_id": order_id,
        "status": "created",
        "charge_id": charge["charge_id"],
        "notes": str(body.get("notes", ""))[:500],
    }
    orders_db.insert(order)
    order_cache.remember(order)
    return order
