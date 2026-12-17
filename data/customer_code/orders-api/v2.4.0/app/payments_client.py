"""Client for payments-api (payments-client 3.0: amounts in cents)."""

import httpx

from app import config

CLIENT_VERSION = "3.0"


def charge(amount: float, idempotency_key: str) -> dict:
    resp = httpx.post(
        f"{config.PAYMENTS_URL}/charge",
        json={"amount_cents": round(amount * 100)},
        headers={"Idempotency-Key": idempotency_key},
        timeout=config.PAYMENTS_TIMEOUT_S,
    )
    resp.raise_for_status()
    return resp.json()
