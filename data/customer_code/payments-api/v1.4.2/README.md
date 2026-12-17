# payments-api

Charges cards for orders-api. One endpoint: `POST /charge` with `{"amount": 49.99}`
(euros, as a number) and an optional `Idempotency-Key` header.

Flow: validate -> take a database connection -> authorise with the card gateway
(run by our card processor) -> write a receipt file -> reply.

Settings live in `app/config.py`; every one can be overridden by an environment variable.
