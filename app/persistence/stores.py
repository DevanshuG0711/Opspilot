"""Open everything a long-running process (API, worker, watcher) keeps in Postgres, on
connection pools: requests and jobs each borrow a connection, and a broken one is replaced."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.persistence.executions import PostgresExecutionLedger
from app.persistence.incidents import PostgresIncidentStore
from app.persistence.jobs import PostgresJobQueue
from app.persistence.users import PostgresUserStore


@dataclass
class Stores:
    incidents: PostgresIncidentStore
    users: PostgresUserStore
    jobs: PostgresJobQueue
    saver: PostgresSaver  # LangGraph checkpoints: the investigations themselves
    executions: PostgresExecutionLedger  # R4c: at most once per approved action


@contextmanager
def open_stores(database_url: str, size: int = 4) -> Iterator[Stores]:
    check = ConnectionPool.check_connection  # test a connection before lending it out
    common = {"min_size": 1, "max_size": size, "check": check, "open": True}
    with (
        ConnectionPool(database_url, kwargs={"autocommit": True}, **common) as pool,
        # LangGraph's saver wants dict rows and no prepared statements
        ConnectionPool(
            database_url,
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
            **common,
        ) as saver_pool,
    ):
        saver = PostgresSaver(saver_pool)
        saver.setup()  # creates the checkpoint tables if missing; safe every time
        yield Stores(
            PostgresIncidentStore(pool.connection),
            PostgresUserStore(pool.connection),
            PostgresJobQueue(pool.connection),
            saver,
            PostgresExecutionLedger(pool.connection),
        )
