from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver


@contextmanager
def open_checkpointer(database_url: str | None) -> Iterator[PostgresSaver | None]:
    """Postgres-backed LangGraph checkpointer, or None when no database is configured."""
    if not database_url:
        yield None
        return
    with PostgresSaver.from_conn_string(database_url) as saver:
        saver.setup()  # creates the checkpoint tables if missing; safe to run every time
        yield saver
