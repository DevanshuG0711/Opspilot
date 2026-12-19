import httpx
import pytest

from app import orders, orders_db, payments_client, order_cache


@pytest.fixture
def stored(monkeypatch):
    rows = []
    monkeypatch.setattr(orders_db, "insert", rows.append)
    monkeypatch.setattr(order_cache, "remember", lambda order: None)
    return rows


def test_an_order_is_charged_and_stored(monkeypatch, stored):
    monkeypatch.setattr(payments_client, "charge", lambda total, idempotency_key: {"charge_id": "ch-7"})
    order = orders.create_order({"total": 30, "notes": "ring twice"})
    assert order["status"] == "created" and order["charge_id"] == "ch-7"
    assert stored == [order]


def test_long_notes_are_cut(monkeypatch, stored):
    monkeypatch.setattr(payments_client, "charge", lambda total, idempotency_key: {"charge_id": "c"})
    assert len(orders.create_order({"total": 1, "notes": "x" * 2000})["notes"]) == 500


def test_a_slow_payments_api_is_a_timeout(monkeypatch, stored):
    def slow(total, idempotency_key):
        raise httpx.ReadTimeout("too slow")

    monkeypatch.setattr(payments_client, "charge", slow)
    with pytest.raises(orders.PaymentsTimeout):
        orders.create_order({"total": 1})
    assert stored == []


def test_a_failing_payments_api_is_reported(monkeypatch, stored):
    def broken(total, idempotency_key):
        raise httpx.HTTPStatusError("502", request=None, response=None)

    monkeypatch.setattr(payments_client, "charge", broken)
    with pytest.raises(orders.PaymentsFailed):
        orders.create_order({"total": 1})
