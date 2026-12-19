import httpx
import pytest

from app import config, payments_client


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def post(url, json, headers, timeout):
        calls.append({"url": url, "headers": headers, "timeout": timeout})
        request = httpx.Request("POST", url)
        return httpx.Response(200, json={"charge_id": "ch-1"}, request=request)

    monkeypatch.setattr(httpx, "post", post)
    return calls


def test_charge_calls_payments_with_the_order_as_idempotency_key(sent):
    assert payments_client.charge(20.0, idempotency_key="ord-1") == {"charge_id": "ch-1"}
    assert sent[0]["url"] == f"{config.PAYMENTS_URL}/charge"
    assert sent[0]["headers"] == {"Idempotency-Key": "ord-1"}


def test_users_never_wait_longer_than_the_payments_timeout(sent):
    payments_client.charge(20.0, idempotency_key="ord-2")
    assert sent[0]["timeout"] == config.PAYMENTS_TIMEOUT_S <= 2


def test_a_payments_error_is_raised(monkeypatch):
    def fail(url, json, headers, timeout):
        return httpx.Response(500, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fail)
    with pytest.raises(httpx.HTTPStatusError):
        payments_client.charge(20.0, idempotency_key="ord-3")
