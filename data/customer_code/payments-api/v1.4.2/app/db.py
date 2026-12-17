"""A small fixed-size pool of database connections."""

import logging
import queue

from app import config

log = logging.getLogger("payments-api")


class PoolExhausted(Exception):
    pass


class ConnectionPool:
    def __init__(self, size: int, wait_s: float):
        self._free: queue.Queue[str] = queue.Queue()
        for n in range(size):
            self._free.put(f"conn-{n}")
        self.wait_s = wait_s

    def acquire(self) -> str:
        try:
            return self._free.get(timeout=self.wait_s)
        except queue.Empty:
            log.error("database connection pool exhausted", extra={"error": "db_pool_exhausted"})
            raise PoolExhausted() from None

    def release(self, conn: str) -> None:
        self._free.put(conn)


pool = ConnectionPool(config.DB_POOL_SIZE, config.DB_POOL_WAIT_S)
