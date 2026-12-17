"""The orders database (Postgres)."""

import os

import psycopg

DATABASE_URL = os.getenv("ORDERS_DATABASE_URL", "postgresql://orders@orders-db/orders")


def insert(order: dict) -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute(
            "insert into orders (id, status, charge_id, notes) values (%s, %s, %s, %s)",
            (order["order_id"], order["status"], order["charge_id"], order["notes"]),
        )
