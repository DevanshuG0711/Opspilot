import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_services.common import extra_faults
from fake_services.common.extra_faults import add_extra_faults, parse_extra_faults


class FakeLogger:
    def __init__(self):
        self.lines = []

    def log(self, level, message, **fields):
        self.lines.append((level, message, fields.get("error")))


def test_parse_accepts_known_kinds_and_rejects_typos():
    assert parse_extra_faults(" export_timeouts, job_failures ") == {
        "export_timeouts",
        "job_failures",
    }
    assert parse_extra_faults("") == set()
    with pytest.raises(ValueError, match="export_timeout"):
        parse_extra_faults("export_timeout")  # a typo must not silently mean "no noise"


def test_auth_callback_fails_two_of_every_three_sign_ins():
    app, logger = FastAPI(), FakeLogger()
    add_extra_faults(app, logger, {"auth_callback"})
    client = TestClient(app)
    codes = [client.get("/auth/callback").status_code for _ in range(6)]
    assert codes == [500, 500, 200, 500, 500, 200]
    assert logger.lines[0][2] == "auth_state_expired"


def test_noise_runs_in_the_background_and_adds_no_endpoint(monkeypatch):
    jobs = []
    monkeypatch.setattr(extra_faults, "every", lambda seconds, job: jobs.append((seconds, job)))
    app, logger = FastAPI(), FakeLogger()
    add_extra_faults(app, logger, {"export_timeouts", "job_failures"})
    for _, job in jobs:
        job()  # run each background job once
    assert sorted(seconds for seconds, _ in jobs) == [3, 4]
    assert {error for _, _, error in logger.lines} == {"export_timeout", "job_lock_busy"}
    assert all(level == "ERROR" for level, _, _ in logger.lines)
    assert "/auth/callback" not in {route.path for route in app.routes}


def test_nothing_extra_by_default(monkeypatch):
    monkeypatch.delenv("EXTRA_FAULTS", raising=False)
    assert add_extra_faults(FastAPI(), FakeLogger()) == set()
