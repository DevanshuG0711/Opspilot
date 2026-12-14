"""Where incidents live between watch cycles (R2b). Postgres for real use, memory for tests.

Every query is parameterised (%s): values never become part of the SQL text.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol

import psycopg
from psycopg.types.json import Jsonb

from app.domain.incidents import IncidentRecord, IncidentStatus
from app.persistence.db import Connect, single


class IncidentStore(Protocol):
    def open_incidents(self) -> list[IncidentRecord]: ...

    def get(self, incident_id: str) -> IncidentRecord | None: ...

    def recent(self, limit: int = 50) -> list[IncidentRecord]: ...  # newest first

    def save(self, record: IncidentRecord) -> None: ...  # insert or update by id


class InMemoryIncidentStore:
    """Same behaviour, no database: tests and --no-db runs (forgotten when the process ends)."""

    def __init__(self):
        self.records: dict[str, IncidentRecord] = {}

    def open_incidents(self) -> list[IncidentRecord]:
        return [r for r in self.records.values() if r.status == IncidentStatus.OPEN]

    def get(self, incident_id: str) -> IncidentRecord | None:
        return self.records.get(incident_id)

    def recent(self, limit: int = 50) -> list[IncidentRecord]:
        return sorted(self.records.values(), key=lambda r: r.id, reverse=True)[:limit]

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
    def __init__(self, connect: Connect):
        self.connect = connect
        with connect() as conn, conn.transaction():
            conn.execute(SCHEMA)  # creates the table once; safe to run every time

    def _many(self, sql: str, params: tuple) -> list[IncidentRecord]:
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [IncidentRecord.model_validate(data) for (data,) in rows]

    def open_incidents(self) -> list[IncidentRecord]:
        return self._many(
            "select data from incidents where status = %s order by id", (IncidentStatus.OPEN,)
        )

    def get(self, incident_id: str) -> IncidentRecord | None:
        found = self._many("select data from incidents where id = %s", (incident_id,))
        return found[0] if found else None

    def recent(self, limit: int = 50) -> list[IncidentRecord]:
        return self._many("select data from incidents order by id desc limit %s", (limit,))

    def save(self, record: IncidentRecord) -> None:
        with self.connect() as conn, conn.transaction():  # committed when the block ends
            conn.execute(UPSERT, (record.id, record.status, Jsonb(record.model_dump(mode="json"))))


@contextmanager
def open_incident_store(database_url: str | None) -> Iterator[IncidentStore]:
    """Postgres when a database is configured, otherwise in memory."""
    if not database_url:
        yield InMemoryIncidentStore()
        return
    with psycopg.connect(database_url, autocommit=True) as conn:
        yield PostgresIncidentStore(single(conn))
