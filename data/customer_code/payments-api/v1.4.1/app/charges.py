"""POST /charge: validate, authorise with the card gateway, write a receipt."""

import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal

from app import config, db, gateway, receipts

log = logging.getLogger("payments-api")

# Charges already processed, by idempotency key: a client that retries the same
# request gets the first result back instead of being charged twice.
_processed: dict[str, dict] = {}


class InvalidRequest(Exception):
    pass


def to_minor_units(amount: float) -> int:
    """49.995 -> 5000 (cents), rounding half up like the card processor does."""
    return int((Decimal(str(amount)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def handle_charge(body: dict, idempotency_key: str | None) -> dict:
    if body and "amount" not in body:
        unknown = ", ".join(sorted(body))
        log.error(
            f"invalid charge request: unknown field '{unknown}', expected 'amount'",
            extra={"error": "invalid_request"},
        )
        raise InvalidRequest(unknown)
    key = idempotency_key or str(uuid.uuid4())
    if key in _processed:
        return _processed[key]

    amount = float(body.get("amount", 0))
    conn = db.pool.acquire()
    try:
        authorization = gateway.authorize(amount, config.CURRENCY)
        charge_id = f"ch-{uuid.uuid4().hex[:12]}"
        result = {
            "charge_id": charge_id,
            "status": "charged",
            "amount_minor": to_minor_units(amount),
            "authorization": authorization,
        }
        receipts.write_receipt(charge_id, result)
    finally:
        db.pool.release(conn)
    _processed[key] = result
    return result
