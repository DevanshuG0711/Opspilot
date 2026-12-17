"""Order cache: recent orders are read from Redis instead of the orders database."""

import json
import logging

import redis

from app import config

log = logging.getLogger("orders-api")


class CacheMisconfigured(Exception):
    pass


def _client() -> redis.Redis:
    if not config.ORDER_CACHE_URL:
        log.error(
            "order cache misconfigured: ORDER_CACHE_URL is not set",
            extra={"error": "config_missing"},
        )
        raise CacheMisconfigured()
    return redis.Redis.from_url(config.ORDER_CACHE_URL)


def remember(order: dict) -> None:
    _client().set(f"order:{order['order_id']}", json.dumps(order), ex=3600)


def lookup(order_id: str) -> dict | None:
    raw = _client().get(f"order:{order_id}")
    return json.loads(raw) if raw else None
