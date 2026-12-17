"""Logs a warning when the process uses most of its memory."""

import logging
import threading
import time

import psutil

log = logging.getLogger("payments-api")
WARN_AT_PERCENT = 90


def _watch(every_s: float) -> None:
    while True:
        used = psutil.virtual_memory().percent
        if used >= WARN_AT_PERCENT:
            log.warning("high memory usage", extra={"memory_used_percent": used})
        time.sleep(every_s)


def start_memory_watch(every_s: float = 15) -> None:
    threading.Thread(target=_watch, args=(every_s,), daemon=True).start()
