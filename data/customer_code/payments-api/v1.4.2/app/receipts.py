"""Writes one receipt file per successful charge."""

import errno
import json
import logging
from pathlib import Path

from app import config

log = logging.getLogger("payments-api")


class DiskFull(Exception):
    pass


def write_receipt(charge_id: str, receipt: dict) -> None:
    path = Path(config.RECEIPT_DIR) / f"{charge_id}.json"
    try:
        path.write_text(json.dumps(receipt), encoding="utf-8")
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            log.error("cannot write receipt: no space left on device", extra={"error": "disk_full"})
            raise DiskFull() from exc
        raise
