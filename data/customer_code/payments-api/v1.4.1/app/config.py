"""payments-api settings. Every value can be overridden by an environment variable."""

import os

# Connections to the payments database. Each charge in progress holds one connection.
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "20"))
DB_POOL_WAIT_S = float(os.getenv("DB_POOL_WAIT_S", "0.05"))

# External card gateway (run by our card processor, not by us).
GATEWAY_URL = os.getenv("GATEWAY_URL", "https://cards.gateway.example:443")
GATEWAY_TIMEOUT_S = float(os.getenv("GATEWAY_TIMEOUT_S", "10"))

# Every successful charge writes a receipt file here.
RECEIPT_DIR = os.getenv("RECEIPT_DIR", "/var/lib/payments/receipts")

CURRENCY = "EUR"
