"""orders-api settings (environment variables override the defaults)."""

import os

PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://payments-api")
# Users wait at most 2 s for an order, so payments-api gets at most 1.5 s.
PAYMENTS_TIMEOUT_S = float(os.getenv("PAYMENTS_TIMEOUT_S", "1.5"))

# Recent orders are kept in a Redis cache. No default: each environment sets its own URL.
ORDER_CACHE_URL = os.getenv("ORDER_CACHE_URL")
