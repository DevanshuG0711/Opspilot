from fastapi.testclient import TestClient

from app import gateway
from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_unknown_fields_get_400():
    assert client.post("/charge", json={"cents": 5}).status_code == 400


def test_gateway_down_gets_503(monkeypatch):
    def down(amount, currency):
        raise gateway.GatewayUnavailable()

    monkeypatch.setattr(gateway, "authorize", down)
    response = client.post("/charge", json={"amount": 5}, headers={"Idempotency-Key": "o-503"})
    assert response.status_code == 503
