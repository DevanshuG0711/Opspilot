# orders-api

Takes orders from the shop: `POST /orders` with `{"total": 49.99, "notes": "..."}`.
It charges the customer through payments-api, then stores the order.
Users wait at most 2 s, so payments-api gets at most 1.5 s (`PAYMENTS_TIMEOUT_S`).
