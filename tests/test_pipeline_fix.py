"""Tests for R7d pipeline-failure fixing: classifier, max-3 cap, ledger, ZIP safety & HTTP."""

import io
import zipfile

import httpx
import pytest

from app.adapters.pipelines.github import (
    GitHubActionsReader,
    GitHubActionsRerunner,
    PipelineError,
    _extract_logs,
)
from app.adapters.pipelines.local import LocalPipelineFixture
from app.domain.pipelines import FailureKind, PipelineAction, PipelineRun
from app.persistence.executions import InMemoryExecutionLedger
from app.services.pipeline_fix import (
    classify_failure,
    decide_pipeline_action,
    excerpt_log,
    handle_pipeline_failure,
)

SERVICES = {"orders-api", "payments-api"}


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _run(run_id: int = 101, *, attempt: int = 1, conclusion: str = "failure") -> dict:
    return {
        "run_id": run_id,
        "repo": "DevanshuG0711/shop-code",
        "workflow": "payments-api-v1.4.2 CI",
        "head_sha": "a" * 40,
        "head_branch": "main",
        "status": "completed",
        "conclusion": conclusion,
        "attempt": attempt,
        "failed_jobs": ["test"],
    }


def test_flaky_reruns_once_per_attempt_via_ledger(tmp_path):
    (tmp_path / "101.json").write_text(
        '{"run_id":101,"repo":"o/r","workflow":"ci","conclusion":"failure","attempt":1}',
        encoding="utf-8",
    )
    (tmp_path / "101.log").write_text(
        "pip install failed: ReadTimeout: 503 Service Unavailable\n", encoding="utf-8"
    )
    fixture = LocalPipelineFixture(tmp_path)
    ledger = InMemoryExecutionLedger()

    first = handle_pipeline_failure(fixture, 101, SERVICES, rerunner=fixture, ledger=ledger)
    second = handle_pipeline_failure(fixture, 101, SERVICES, rerunner=fixture, ledger=ledger)

    assert first.verdict.kind == FailureKind.FLAKY
    assert first.action == PipelineAction.RERUN
    assert first.rerun_result["status"] == "done"
    assert second.rerun_result["status"] == "skipped"
    assert fixture.reruns == [101]


def test_flaky_stops_at_max_three_attempts():
    run = PipelineRun(**_run(attempt=3))
    decision = decide_pipeline_action(run, "ConnectionResetError from registry", SERVICES)
    assert decision.verdict.kind == FailureKind.FLAKY
    assert decision.action == PipelineAction.ESCALATE
    assert "max attempts" in decision.reason


def test_real_signal_beats_flaky_and_builds_r6_fix_report():
    log = (
        "\x1b[31mReadTimeout talking to cache\x1b[0m\n"
        "FAILED tests/test_charge.py::test_pool - AssertionError: 5 != 20\n"
        "payments-api/app/config.py:6: AssertionError\n"
        "tests/test_charge.py:12: assert\n"
    )
    run = PipelineRun(**_run(attempt=1))
    called = []
    verdict = classify_failure(run, log, SERVICES)
    assert verdict.kind == FailureKind.REAL
    assert verdict.service == "payments-api"
    assert verdict.version == "v1.4.2"
    assert verdict.code_locations == [
        {
            "service": "payments-api",
            "file": "app/config.py",
            "line": 6,
            "reason": "referenced in failed pipeline log",
        }
    ]
    decision = decide_pipeline_action(run, log, SERVICES)
    assert decision.action == PipelineAction.FIX_TRACK
    assert decision.fix_report["change_code"] is True
    assert decision.fix_report["root_cause_service"] == "payments-api"
    assert called == []


def test_real_without_known_service_and_unknown_escalate():
    run = PipelineRun(**_run(attempt=1))
    run.workflow = "unknown-svc CI"
    no_svc = decide_pipeline_action(run, "FAILED test_x.py - AssertionError", SERVICES)
    assert no_svc.verdict.kind == FailureKind.REAL
    assert no_svc.action == PipelineAction.ESCALATE

    ambiguous = decide_pipeline_action(run, "something exited with code 1", SERVICES)
    assert ambiguous.verdict.kind == FailureKind.UNKNOWN
    assert ambiguous.action == PipelineAction.ESCALATE

    ok = decide_pipeline_action(PipelineRun(**_run(conclusion="success")), "all green", SERVICES)
    assert ok.action == PipelineAction.SKIP


def test_excerpt_strips_ansi_and_caps_length():
    raw = "\n".join(f"\x1b[32mline {i}\x1b[0m" for i in range(200)) + "\nFAILED tests/a.py"
    out = excerpt_log(raw, max_lines=30, max_chars=400)
    assert "\x1b[" not in out
    assert "FAILED tests/a.py" in out
    assert len(out) <= 400


def test_classify_matches_timestamped_github_actions_failed_line():
    log = "2026-12-19T20:45:09.5152738Z FAILED tests/test_sandbox.py::test_timeout\n"
    verdict = classify_failure(PipelineRun(**_run()), log, SERVICES)
    assert verdict.kind == FailureKind.REAL
    assert "pytest FAILED" in verdict.signals


def test_extract_logs_skips_traversal_and_rejects_bad_zip():
    good = _make_zip(
        {
            "0_test.txt": b"FAILED tests/a.py\n",
            "../evil.txt": b"should be skipped\n",
            "binary.bin": b"\x00\x01",
        }
    )
    text = _extract_logs(good)
    assert "FAILED tests/a.py" in text
    assert "evil.txt" not in text
    assert "binary.bin" not in text
    with pytest.raises(PipelineError):
        _extract_logs(b"not a zip")


def test_github_actions_reader_and_rerunner_mock_transport():
    secret = "ghp_super_secret_do_not_leak"
    seen = []
    archive = _make_zip({"test/1_pytest.txt": b"503 Service Unavailable\n"})

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(
                200,
                json={"workflow_runs": [{"id": 7, "name": "ci", "conclusion": "failure"}]},
            )
        if request.url.path.endswith("/actions/runs/7"):
            return httpx.Response(
                200,
                json={
                    "id": 7,
                    "name": "ci",
                    "head_sha": "b" * 40,
                    "head_branch": "main",
                    "status": "completed",
                    "conclusion": "failure",
                    "run_attempt": 1,
                },
            )
        if request.url.path.endswith("/jobs"):
            return httpx.Response(200, json={"jobs": [{"name": "pytest", "conclusion": "failure"}]})
        if request.url.path.endswith("/logs"):
            return httpx.Response(200, content=archive)
        if request.url.path.endswith("/rerun-failed-jobs"):
            return httpx.Response(201, json={})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    reader = GitHubActionsReader("DevanshuG0711/shop-code", token=secret, transport=transport)
    runs = reader.failed_runs(limit=5)
    assert runs[0]["run_id"] == 7
    detail = reader.run(7)
    assert detail["failed_jobs"] == ["pytest"]
    assert "503 Service Unavailable" in reader.failed_log(7)
    assert all(method == "GET" for method, _ in seen)

    rerunner = GitHubActionsRerunner("DevanshuG0711/shop-code", token=secret, transport=transport)
    res = rerunner.rerun_failed(7)
    assert res == {"run_id": 7, "http_status": 201}
    assert seen[-1] == ("POST", "/repos/DevanshuG0711/shop-code/actions/runs/7/rerun-failed-jobs")

    def boom(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"boom {secret}")

    bad = GitHubActionsReader(
        "DevanshuG0711/shop-code", token=secret, transport=httpx.MockTransport(boom)
    )
    with pytest.raises(PipelineError) as exc:
        bad.failed_runs()
    assert secret not in str(exc.value)
