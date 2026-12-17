"""Client for payments-api."""

import httpx

from app import config

CLIENT_VERSION = "2.6"


def charge(amount: float, idempotency_key: str) -> dict:
    resp = httpx.post(
        f"{config.PAYMENTS_URL}/charge",
        json={"amount": amount},
        headers={"Idempotency-Key": idempotency_key},
        timeout=config.PAYMENTS_TIMEOUT_S,
    )
    resp.raise_for_status()
    return resp.json()
