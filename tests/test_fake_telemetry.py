import logging
from types import SimpleNamespace

from fastapi import FastAPI
from pydantic import SecretStr

from app.adapters.executor.local import FAST_EXPORT, LocalPlatform
from fake_services.common import telemetry
from fake_services.common.telemetry import JsonLogger, setup_azure_monitor


def test_app_insights_stays_off_without_a_connection_string(monkeypatch):
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    assert setup_azure_monitor(FastAPI(), "payments-api", "v1", gauges={}) is False


class Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


def test_log_lines_also_go_to_python_logging_with_their_fields(tmp_path, monkeypatch):
    # Python logging is what the App Insights exporter listens to.
    monkeypatch.setattr(telemetry, "LOG_DIR", tmp_path)
    logger = JsonLogger("payments-api", "v1.4.2")
    capture = Capture()
    logger.py_logger.addHandler(capture)
    try:
        # 'filename' is a name Python logging reserves; it must not crash the log call
        logger.log("ERROR", "disk full", error="disk_full", filename="receipt.pdf")
    finally:
        logger.py_logger.removeHandler(capture)

    record = capture.records[0]
    assert record.levelno == logging.ERROR
    assert record.getMessage() == "disk full"
    assert record.error == "disk_full"
    assert record.field_filename == "receipt.pdf"
    assert "disk full" in (tmp_path / "payments-api.jsonl").read_text()  # file log kept too


def test_platform_passes_the_connection_string_only_when_set():
    with_key = SimpleNamespace(
        applicationinsights_connection_string=SecretStr("InstrumentationKey=x")
    )
    env = LocalPlatform.from_settings(with_key).env
    assert env["APPLICATIONINSIGHTS_CONNECTION_STRING"] == "InstrumentationKey=x"
    assert FAST_EXPORT.items() <= env.items()
    without = SimpleNamespace(applicationinsights_connection_string=None)
    assert LocalPlatform.from_settings(without).env == {}
