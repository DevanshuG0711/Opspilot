import uuid

import psycopg
import pytest

from app.persistence.db import single
from app.persistence.executions import InMemoryExecutionLedger, PostgresExecutionLedger

LOCAL_DB = "postgresql://opspilot:opspilot@127.0.0.1:5432/opspilot"  # compose.yaml


@pytest.fixture
def postgres_ledger():
    """Real Postgres in a throwaway schema, dropped at the end."""
    try:
        conn = psycopg.connect(LOCAL_DB, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("local Postgres is not running (docker compose up -d --wait)")
    schema = f"test_{uuid.uuid4().hex[:8]}"  # made here, never from input
    conn.execute(f"create schema {schema}")
    conn.execute(f"set search_path = {schema}")
    yield PostgresExecutionLedger(single(conn))
    conn.execute(f"drop schema {schema} cascade")
    conn.close()


@pytest.fixture(params=["memory", "postgres"])
def ledger(request):
    if request.param == "memory":
        return InMemoryExecutionLedger()
    return request.getfixturevalue("postgres_ledger")


def test_only_the_first_claim_wins(ledger):
    action = {"type": "restart", "service": "payments-api"}
    assert ledger.claim("inc-1", action) is None  # ours
    assert ledger.claim("inc-1", action) is not None  # someone already did (or is doing) it
    assert ledger.claim("inc-2", action) is None  # another incident is another key


def test_finished_actions_keep_their_outcome(postgres_ledger):
    postgres_ledger.claim("inc-1", {"type": "restart", "service": "payments-api"})
    assert postgres_ledger.get("inc-1")["finished_at"] is None
    postgres_ledger.finish("inc-1", "done", "restart payments-api")
    row = postgres_ledger.get("inc-1")
    assert row["status"] == "done" and row["detail"] == "restart payments-api"
    assert row["finished_at"] >= row["started_at"]
