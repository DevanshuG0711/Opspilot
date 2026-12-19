import pytest

from app import config


@pytest.fixture(autouse=True)
def receipts_in_tmp(tmp_path, monkeypatch):
    """Receipts go to a temporary folder instead of /var/lib/payments."""
    monkeypatch.setattr(config, "RECEIPT_DIR", str(tmp_path))
    return tmp_path
