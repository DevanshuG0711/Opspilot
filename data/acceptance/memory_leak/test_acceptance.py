import tracemalloc

import pytest

from app import charges, config, gateway, receipts

ROUND = 30_000  # distinct orders per round


@pytest.fixture(autouse=True)
def no_outside_calls(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RECEIPT_DIR", str(tmp_path))
    monkeypatch.setattr(gateway, "authorize", lambda amount, currency: "auth")
    monkeypatch.setattr(receipts, "write_receipt", lambda charge_id, receipt: None)


def charge_round(name: str) -> int:
    before = tracemalloc.get_traced_memory()[0]
    for n in range(ROUND):
        charges.handle_charge({"amount": 1}, f"{name}-{n}")
    return tracemalloc.get_traced_memory()[0] - before


def test_memory_stops_growing_with_more_distinct_orders():
    tracemalloc.start()
    try:
        charge_round("warm-up")  # a bounded store fills up here
        second = charge_round("second")
        third = charge_round("third")
    finally:
        tracemalloc.stop()
    # an unbounded store grows by the same amount every round (several MB)
    assert second + third < 2_000_000


def test_a_recent_retry_still_gets_the_first_result():
    first = charges.handle_charge({"amount": 3}, "recent-order")
    for n in range(100):
        charges.handle_charge({"amount": 1}, f"other-{n}")
    assert charges.handle_charge({"amount": 3}, "recent-order")["charge_id"] == first["charge_id"]
