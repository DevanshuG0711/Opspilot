"""R4c: the executor's ledger. One row per approved action, written BEFORE the action runs, so
a retried step can never act twice (at most once), and finished_at shows when it ended."""

from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from app.persistence.db import Connect

SCHEMA = """create table if not exists executions (
    key text primary key,  -- the investigation thread: one action per incident
    action jsonb not null,
    status text not null default 'started',  -- started | done | failed
    detail text,
    started_at timestamptz not null default now(),
    finished_at timestamptz
)"""

CLAIM = """insert into executions (key, action) values (%s, %s)
on conflict (key) do nothing
returning key"""


class InMemoryExecutionLedger:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    def claim(self, key: str, action: dict) -> str | None:
        if key in self.rows:
            return self.rows[key]["started_at"]
        self.rows[key] = {"action": action, "status": "started", "started_at": now()}
        return None

    def finish(self, key: str, status: str, detail: str) -> None:
        self.rows[key].update(status=status, detail=detail, finished_at=now())


class PostgresExecutionLedger:
    def __init__(self, connect: Connect):
        self.connect = connect
        with connect() as conn, conn.transaction():
            conn.execute(SCHEMA)

    def claim(self, key: str, action: dict) -> str | None:
        """None: this call owns the action now. Otherwise: when it was first claimed."""
        with self.connect() as conn, conn.transaction():
            if conn.execute(CLAIM, (key, Jsonb(action))).fetchone():
                return None
            row = conn.execute("select started_at from executions where key = %s", (key,))
            return row.fetchone()[0].isoformat()

    def finish(self, key: str, status: str, detail: str) -> None:
        with self.connect() as conn, conn.transaction():
            conn.execute(
                "update executions set status = %s, detail = %s, finished_at = now() "
                "where key = %s",
                (status, detail, key),
            )

    def get(self, key: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                "select status, detail, started_at, finished_at from executions where key = %s",
                (key,),
            ).fetchone()
        if not row:
            return None
        return {"status": row[0], "detail": row[1], "started_at": row[2], "finished_at": row[3]}


def now() -> str:
    return datetime.now(UTC).isoformat()
