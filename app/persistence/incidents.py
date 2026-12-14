"""Where incidents live between watch cycles (R2b). Postgres for real use, memory for tests.

Every query is parameterised (%s): values never become part of the SQL text.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol

import psycopg
from psycopg.types.json import Jsonb

from app.domain.incidents import IncidentRecord, IncidentStatus


class IncidentStore(Protocol):
    def open_incidents(self) -> list[IncidentRecord]: ...

    def get(self, incident_id: str) -> IncidentRecord | None: ...

    def save(self, record: IncidentRecord) -> None: ...  # insert or update by id


class InMemoryIncidentStore:
    """Same behaviour, no database: tests and --no-db runs (forgotten when the process ends)."""

    def __init__(self):
        self.records: dict[str, IncidentRecord] = {}

    def open_incidents(self) -> list[IncidentRecord]:
        return [r for r in self.records.values() if r.status == IncidentStatus.OPEN]

    def get(self, incident_id: str) -> IncidentRecord | None:
        return self.records.get(incident_id)

    def save(self, record: IncidentRecord) -> None:
        self.records[record.id] = record


SCHEMA = """create table if not exists incidents (
    id text primary key,
    status text not null,
    data jsonb not null,  -- the whole IncidentRecord
    updated_at timestamptz not null default now()
)"""

UPSERT = """insert into incidents (id, status, data) values (%s, %s, %s)
on conflict (id) do update
set status = excluded.status, data = excluded.data, updated_at = now()"""


class PostgresIncidentStore:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn
        with conn.transaction():
            conn.execute(SCHEMA)  # creates the table once; safe to run every time

    def open_incidents(self) -> list[IncidentRecord]:
        rows = self.conn.execute(
            "select data from incidents where status = %s order by id", (IncidentStatus.OPEN,)
        ).fetchall()
        return [IncidentRecord.model_validate(data) for (data,) in rows]

    def get(self, incident_id: str) -> IncidentRecord | None:
        row = self.conn.execute(
            "select data from incidents where id = %s", (incident_id,)
        ).fetchone()
        return IncidentRecord.model_validate(row[0]) if row else None

    def save(self, record: IncidentRecord) -> None:
        with self.conn.transaction():  # committed when the block ends
            self.conn.execute(
                UPSERT, (record.id, record.status, Jsonb(record.model_dump(mode="json")))
            )


@contextmanager
def open_incident_store(database_url: str | None) -> Iterator[IncidentStore]:
    """Postgres when a database is configured, otherwise in memory."""
    if not database_url:
        yield InMemoryIncidentStore()
        return
    with psycopg.connect(database_url, autocommit=True) as conn:
        yield PostgresIncidentStore(conn)
