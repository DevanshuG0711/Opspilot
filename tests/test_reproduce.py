"""R6c: a reproduction test counts only if the sandbox shows it fails with an assertion on the
running release (old tests still green) and, for a deploy regression, passes on the previous
release. Fake sandbox + fake LLM: no Docker, no tokens."""

from pathlib import Path

import pytest

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.agents.reproduce import (
    REPRO_PATH,
    check_repro,
    make_reproducer,
    pick_service,
)
from app.domain.fixes import ReproTest, SuiteRun, SuiteStatus

code = LocalCodeSnapshots(Path("data/customer_code"), KNOWN_SERVICES)
NEW = "tests.test_opspilot_repro::test_pool"
OLD = "tests.test_charges::test_a_retried_request_is_not_charged_twice"
TEST = "def test_pool():\n    assert False\n"


class FakeSandbox:
    """Answers runs in order; remembers what it was asked to run."""

    def __init__(self, *runs: SuiteRun):
        self.runs = list(runs)
        self.calls = []

    def run(self, files, paths):
        self.calls.append((files, paths))
        return self.runs.pop(0)


def failed(*names, message="assert 5 >= 20"):
    return SuiteRun(
        status=SuiteStatus.FAILED,
        failed=len(names),
        failing=list(names),
        messages=dict.fromkeys(names, message),
    )


PASSED = SuiteRun(status=SuiteStatus.PASSED, passed=18)


def test_a_failing_assertion_that_passes_before_the_deploy_counts():
    sandbox = FakeSandbox(failed(NEW), PASSED)
    why, _ = check_repro(sandbox, {"app/config.py": "x"}, {"app/config.py": "y"}, TEST)
    assert why is None
    (now, now_paths), (before, before_paths) = sandbox.calls
    assert now[REPRO_PATH] == TEST and now_paths == ["tests"]  # with every existing test
    assert before["app/config.py"] == "y" and before_paths == [REPRO_PATH]


@pytest.mark.parametrize(
    ("runs", "reason"),
    [
        ((PASSED,), "PASSES on the released code"),
        ((SuiteRun(status=SuiteStatus.ERROR),), "did not complete cleanly"),
        ((SuiteRun(status=SuiteStatus.TIMEOUT),), "did not complete cleanly"),
        ((failed(NEW, OLD),), "existing tests now fail"),
        ((failed(NEW, message="AttributeError: no attribute 'x'"),), "not an assertion"),
        ((failed(NEW, message="ModuleNotFoundError: x"),), "not an assertion"),
        ((failed(NEW), failed(NEW)), "does not pass on the previous release"),
    ],
)
def test_a_test_that_proves_nothing_is_rejected(runs, reason):
    why, _ = check_repro(FakeSandbox(*runs), {}, {}, TEST)
    assert reason in why


@pytest.mark.parametrize(
    "content",
    [
        "x = 1\n",  # no test at all
        "import pytest\n\n@pytest.mark.skip\ndef test_a():\n    assert False\n",
        "import pytest\n\n@pytest.mark.xfail\ndef test_a():\n    assert False\n",
        "import subprocess\n\ndef test_a():\n    subprocess.run(['curl', 'x'])\n",
        "def test_a():\n    assert False\n" + "\n" * 200,
    ],
)
def test_suspicious_files_never_reach_the_sandbox(content):
    sandbox = FakeSandbox()
    why, _ = check_repro(sandbox, {}, None, content)
    assert why and sandbox.calls == []


def test_without_a_regression_the_previous_release_is_not_asked():
    sandbox = FakeSandbox(failed(NEW))
    assert check_repro(sandbox, {}, None, TEST)[0] is None
    assert len(sandbox.calls) == 1


REPORT = {
    "root_cause_service": "payments-api",
    "cause_class": "config",
    "evidence": ["database connection pool exhausted"],
    "code_locations": [
        {"service": "payments-api", "file": "app/config.py", "line": 6, "reason": "pool 5"},
        {"service": "orders-api", "file": "app/main.py", "line": 22, "reason": "502"},
    ],
}


def test_the_root_cause_service_is_chosen_when_it_has_a_location():
    assert pick_service(REPORT, KNOWN_SERVICES) == "payments-api"
    other = {**REPORT, "root_cause_service": "billing-api"}
    assert pick_service(other, KNOWN_SERVICES) == "payments-api"  # first located known service
    with pytest.raises(ValueError):
        pick_service({**REPORT, "code_locations": []}, KNOWN_SERVICES)


class ScriptedWriter:
    def __init__(self, *tests):
        self.tests = list(tests)
        self.prompts = []

    def with_structured_output(self, schema):
        assert schema is ReproTest
        return self

    def invoke(self, messages):
        self.prompts.append(messages[-1][1])
        return self.tests.pop(0)


def test_a_rejected_test_goes_back_with_the_reason_then_one_is_accepted():
    broken = ReproTest(explanation="first", content="def test_pool():\n    import nope\n")
    good = ReproTest(explanation="pool default too small", content=TEST)
    writer = ScriptedWriter(broken, good)
    sandbox = FakeSandbox(
        failed(NEW, message="ModuleNotFoundError: No module named 'nope'"), failed(NEW), PASSED
    )
    reproduce = make_reproducer(writer, code, sandbox, KNOWN_SERVICES)
    result = reproduce(REPORT, LocalTelemetry(Path("data/scenarios/bad_deploy")))

    assert (result.service, result.version, result.previous) == ("payments-api", "v1.4.2", "v1.4.1")
    assert result.regression  # app/config.py changed in the v1.4.2 deploy
    assert result.accepted and result.test == TEST
    assert [a.rejected is None for a in result.attempts] == [False, True]
    first, second = writer.prompts
    assert "DB_POOL_SIZE" in first and "tests/conftest.py (existing test)" in first
    assert "REJECTED" in second and "not an assertion" in second and "import nope" in second


def test_it_gives_up_after_the_last_try():
    writer = ScriptedWriter(*[ReproTest(explanation="x", content=TEST)] * 3)
    reproduce = make_reproducer(writer, code, FakeSandbox(PASSED, PASSED, PASSED), KNOWN_SERVICES)
    result = reproduce(REPORT, LocalTelemetry(Path("data/scenarios/bad_deploy")))
    assert not result.accepted and result.test is None and len(result.attempts) == 3
