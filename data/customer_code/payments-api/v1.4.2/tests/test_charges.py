import uuid

import pytest

from app import charges, gateway


@pytest.fixture
def card_gateway(monkeypatch):
    calls = []

    def authorize(amount, currency):
        calls.append((amount, currency))
        return f"auth-{len(calls)}"

    monkeypatch.setattr(gateway, "authorize", authorize)
    return calls


@pytest.mark.parametrize(
    ("amount", "minor"), [(10, 1000), (0.01, 1), (49.995, 5000), (19.994, 1999)]
)
def test_amounts_become_cents_rounding_half_up(amount, minor):
    assert charges.to_minor_units(amount) == minor


def test_a_charge_is_authorised_and_gets_a_receipt(card_gateway, receipts_in_tmp):
    result = charges.handle_charge({"amount": 12.5}, f"order-{uuid.uuid4()}")
    assert result["status"] == "charged"
    assert result["amount_minor"] == 1250
    assert card_gateway == [(12.5, "EUR")]
    assert (receipts_in_tmp / f"{result['charge_id']}.json").exists()


def test_a_retried_request_is_not_charged_twice(card_gateway):
    key = f"order-{uuid.uuid4()}"
    first = charges.handle_charge({"amount": 5}, key)
    again = charges.handle_charge({"amount": 5}, key)
    assert again["charge_id"] == first["charge_id"]
    assert len(card_gateway) == 1


def test_different_orders_are_different_charges(card_gateway):
    one = charges.handle_charge({"amount": 5}, f"order-{uuid.uuid4()}")
    two = charges.handle_charge({"amount": 5}, f"order-{uuid.uuid4()}")
    assert one["charge_id"] != two["charge_id"]


def test_a_request_without_amount_is_rejected(card_gateway):
    with pytest.raises(charges.InvalidRequest):
        charges.handle_charge({"total": 5}, "order-x")
    assert card_gateway == []
