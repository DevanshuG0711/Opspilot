"""Calls the external card gateway to authorise a charge."""

import logging

import httpx

from app import config

log = logging.getLogger("payments-api")


class GatewayUnavailable(Exception):
    pass


def authorize(amount: float, currency: str) -> str:
    url = httpx.URL(config.GATEWAY_URL)
    try:
        resp = httpx.post(
            f"{config.GATEWAY_URL}/v1/authorize",
            json={"amount": amount, "currency": currency},
            timeout=config.GATEWAY_TIMEOUT_S,
        )
        resp.raise_for_status()
    except httpx.ConnectError as exc:
        log.error(
            f"card gateway unreachable: connection refused ({url.host}:{url.port})",
            extra={"error": "gateway_unavailable"},
        )
        raise GatewayUnavailable() from exc
    return resp.json()["authorization_id"]
