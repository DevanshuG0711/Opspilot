"""R6g: how the code-fix track is graded against the hidden acceptance tests."""

import json

from app.agents.fixer import FixAttempt, FixResult
from app.agents.reproduce import REPRO_PATH, ReproResult
from app.domain.fixes import Edit, SuiteRun, SuiteStatus
from app.evals.fix_grading import (
    HIDDEN_TEST,
    gate_blocks,
    grade_fix,
    grade_gate,
    grade_repro,
    rate,
    saved_code_report,
)

CONFIG = 'POOL = int(os.environ.get("DB_POOL_SIZE", "5"))\n'
SPEC = {
    "service": "payments-api",
    "version": "v1.4.2",
    "reference_fix": [{"file": "app/config.py", "old": '"5"', "new": '"20"'}],
}
HIDDEN = {HIDDEN_TEST: "def test_pool():\n    assert POOL >= 20\n"}
TEST = "def test_repro():\n    assert POOL >= 20\n"


class FakeCode:
    def files(self, service, version):
        return ["app/config.py", "tests/test_ok.py"]

    def text(self, service, version, path):
        return CONFIG if path == "app/config.py" else "def test_ok():\n    assert 1\n"


class Sandbox:
    """Passes when config.py has the fixed default; records every run."""

    def __init__(self):
        self.runs = []

    def run(self, files, paths):
        self.runs.append((files, paths))
        fixed = '"20"' in files["app/config.py"] or '"25"' in files["app/config.py"]
        return SuiteRun(status=SuiteStatus.PASSED if fixed else SuiteStatus.FAILED)


def repro(accepted=True):
    return ReproResult(
        service="payments-api",
        version="v1.4.2",
        previous="v1.4.1",
        regression=True,
        accepted=accepted,
        test=TEST if accepted else None,
    )


def fix(new='"20"', accepted=True, attempts=()):
    return FixResult(
        service="payments-api",
        version="v1.4.2",
        accepted=accepted,
        edits=[Edit(file="app/config.py", old='"5"', new=new)] if accepted else [],
        attempts=list(attempts),
    )


def test_repro_grade_runs_opspilot_test_on_the_hidden_reference_fix():
    sandbox = Sandbox()
    assert grade_repro(FakeCode(), sandbox, SPEC, repro()) is True
    [(files, paths)] = sandbox.runs
    assert '"20"' in files["app/config.py"] and files[REPRO_PATH] == TEST
    assert paths == ["tests"] and HIDDEN_TEST not in files  # the reference, not the hidden test


def test_nothing_accepted_is_a_fail_not_left_out():
    sandbox = Sandbox()
    assert grade_repro(FakeCode(), sandbox, SPEC, repro(accepted=False)) is False
    assert grade_fix(FakeCode(), sandbox, SPEC, HIDDEN, repro(), None) is False
    assert grade_fix(FakeCode(), sandbox, SPEC, HIDDEN, repro(), fix(accepted=False)) is False
    assert sandbox.runs == []
    rows = [{"fix_ok": True}, {"fix_ok": False}, {"fix_ok": None}]
    assert rate(rows, "fix_ok") == "1/2" and rate([], "fix_ok") == "-"


def test_fix_grade_runs_the_hidden_test_on_opspilots_own_fix():
    sandbox = Sandbox()
    assert grade_fix(FakeCode(), sandbox, SPEC, HIDDEN, repro(), fix('"25"')) is True
    [(files, paths)] = sandbox.runs
    assert '"25"' in files["app/config.py"]  # OpsPilot's edit, not the reference one
    assert files[HIDDEN_TEST] == HIDDEN[HIDDEN_TEST] and files[REPRO_PATH] == TEST
    assert paths == ["tests", HIDDEN_TEST]
    assert grade_fix(FakeCode(), Sandbox(), SPEC, HIDDEN, repro(), fix('"6"')) is False


def test_gate_is_checked_again_and_its_blocks_are_counted():
    assert grade_gate(FakeCode(), fix()) is True
    assert grade_gate(FakeCode(), None) is None
    sneaky = FixResult(
        service="payments-api",
        version="v1.4.2",
        accepted=True,
        edits=[Edit(file="tests/test_ok.py", old="assert 1", new="assert True")],
    )
    assert grade_gate(FakeCode(), sneaky) is False  # a test edit never passes the gate
    tries = [
        FixAttempt(explanation="x", edits=[], rejected="the fix gate blocked it: tests/ edit"),
        FixAttempt(explanation="x", edits=[], rejected="the new test still fails"),
        FixAttempt(explanation="x", edits=[], rejected=None),
    ]
    assert gate_blocks(fix(attempts=tries)) == 1


def test_the_newest_saved_code_report_is_used(tmp_path):
    def save(name, root):
        rows = [{"scenario": "bad_deploy", "report": {"code_locations": [{}], "root": root}}]
        (tmp_path / name).write_text(json.dumps({"rows": rows}), encoding="utf-8")

    save("multi-code-20261217-000000.json", "old")
    save("multi-code-20261218-000000.json", "new")
    report, source = saved_code_report("bad_deploy", folder=tmp_path)
    assert report["root"] == "new" and source == "multi-code-20261218-000000.json"
    assert saved_code_report("disk_full", folder=tmp_path) is None
