import shutil
from pathlib import Path

import pytest

from app.adapters.telemetry.local import LocalTelemetry

SCENARIO = Path("data/scenarios/bad_deploy")


def test_logs_metrics_and_deploys_are_readable():
    t = LocalTelemetry(SCENARIO)
    assert any(line.get("error") == "db_pool_exhausted" for line in t.get_logs("payments-api"))
    assert t.get_metrics("orders-api")["service"] == "orders-api"
    deploys = t.get_deploys("payments-api")
    assert deploys and all(d["service"] == "payments-api" for d in deploys)


def test_limit_is_respected():
    assert len(LocalTelemetry(SCENARIO).get_logs("orders-api", limit=5)) == 5


def test_unknown_service_is_rejected():
    with pytest.raises(ValueError):
        LocalTelemetry(SCENARIO).get_logs("../answer")


def test_adapter_works_without_the_answer_key(tmp_path):
    for p in SCENARIO.iterdir():
        if p.name != "answer.json":
            shutil.copy(p, tmp_path / p.name)
    t = LocalTelemetry(tmp_path)
    t.get_logs("orders-api")
    t.get_metrics("payments-api")
    t.get_deploys("orders-api")
