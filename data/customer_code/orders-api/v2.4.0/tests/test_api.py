import httpx
from fastapi.testclient import TestClient

from app import orders_db, payments_client, order_cache
from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_a_slow_payments_api_gets_504(monkeypatch):
    def slow(total, idempotency_key):
        raise httpx.ReadTimeout("too slow")

    monkeypatch.setattr(payments_client, "charge", slow)
    monkeypatch.setattr(orders_db, "insert", lambda order: None)
    monkeypatch.setattr(order_cache, "remember", lambda order: None)
    assert client.post("/orders", json={"total": 3}).status_code == 504
