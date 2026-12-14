"""How stores get a database connection: one connection (scripts, tests) or a pool (the API,
where several requests run at once and must not share one connection)."""

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

import psycopg

Connect = Callable[[], AbstractContextManager[psycopg.Connection]]


def single(conn: psycopg.Connection) -> Connect:
    return lambda: nullcontext(conn)
