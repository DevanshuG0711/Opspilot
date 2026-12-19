import errno
from pathlib import Path

import httpx
import pytest

from app import config, db, gateway, receipts


def test_pool_hands_out_and_takes_back_connections():
    pool = db.ConnectionPool(size=2, wait_s=0.01)
    first, second = pool.acquire(), pool.acquire()
    assert first != second
    pool.release(first)
    assert pool.acquire() == first


def test_an_empty_pool_fails_fast():
    pool = db.ConnectionPool(size=1, wait_s=0.01)
    pool.acquire()
    with pytest.raises(db.PoolExhausted):
        pool.acquire()


def test_pool_size_can_be_set_per_environment():
    assert isinstance(config.DB_POOL_SIZE, int) and config.DB_POOL_SIZE > 0


def test_unreachable_gateway_is_reported(monkeypatch):
    def refuse(*args, **kwargs):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "post", refuse)
    with pytest.raises(gateway.GatewayUnavailable):
        gateway.authorize(10, "EUR")


def test_gateway_returns_the_authorisation_id(monkeypatch):
    request = httpx.Request("POST", "https://gateway.test/v1/authorize")

    def accept(url, json, timeout):
        assert url.endswith("/v1/authorize") and json == {"amount": 10, "currency": "EUR"}
        return httpx.Response(200, json={"authorization_id": "auth-9"}, request=request)

    monkeypatch.setattr(httpx, "post", accept)
    assert gateway.authorize(10, "EUR") == "auth-9"


def test_a_full_disk_is_reported(monkeypatch):
    def no_space(self, *args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "write_text", no_space)
    with pytest.raises(receipts.DiskFull):
        receipts.write_receipt("ch-1", {"status": "charged"})
