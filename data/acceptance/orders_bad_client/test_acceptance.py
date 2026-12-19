import httpx

from app import payments_client


def test_charge_sends_amount_in_currency_units(monkeypatch):
    sent = []

    def post(url, json=None, **kwargs):
        sent.append(json)
        return httpx.Response(200, json={"charge_id": "ch-1"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    payments_client.charge(49.99, idempotency_key="ord-1")
    assert sent and sent[0].get("amount") == 49.99
