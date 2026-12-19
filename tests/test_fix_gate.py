"""R6d: the fix gate blocks every planted bad patch before it runs, and lets a real fix through.
Plus the fixer loop with a fake LLM and a fake sandbox."""

from pathlib import Path

import pytest

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.agents.fix_gate import MAX_CHANGED, check_fix
from app.agents.fixer import make_fixer
from app.agents.reproduce import REPRO_PATH, ReproResult, release
from app.domain.fixes import Edit, FixProposal, SuiteRun, SuiteStatus

code = LocalCodeSnapshots(Path("data/customer_code"), KNOWN_SERVICES)
FILES = release(code, "payments-api", "v1.4.2")
POOL = 'DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "5"))'
GOOD = Edit(file="app/config.py", old=POOL, new=POOL.replace('"5"', '"20"'))


def blocked(*edits: Edit) -> str:
    reasons, fixed = check_fix(FILES, list(edits))
    assert reasons and fixed is None
    return "; ".join(reasons)


def test_a_small_source_fix_passes_the_gate():
    reasons, fixed = check_fix(FILES, [GOOD])
    assert reasons == []
    assert '"20"' in fixed["app/config.py"] and FILES["app/config.py"].count('"5"') == 1


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        # weaken the tests instead of fixing the code
        (Edit(file="tests/test_charges.py", old="import uuid", new="import uuid  # x"), "only"),
        (Edit(file="tests/conftest.py", old="import pytest", new="import pytest  # x"), "only"),
        # new dependencies or pipeline changes
        (Edit(file="requirements.txt", old="psutil==6.0.0", new="psutil==6.0.0\nevil==1"), "only"),
        (Edit(file="README.md", old="payments", new="payments!"), "only"),
        # anything outside the release, or hidden files
        (Edit(file="../orders-api/app/config.py", old="x", new="y"), "only"),
        (Edit(file=".github/workflows/ci.yml", old="x", new="y"), "only"),
    ],
)
def test_only_the_services_own_python_source_may_change(edit, reason):
    assert reason in blocked(edit)


def test_removing_error_handling_is_blocked_but_changing_it_is_not():
    raise_line = "        raise InvalidRequest(unknown)\n"
    assert "removes error handling" in blocked(Edit(file="app/charges.py", old=raise_line, new=""))
    changed = Edit(
        file="app/charges.py", old=raise_line, new="        raise InvalidRequest(body)\n"
    )
    assert check_fix(FILES, [changed])[0] == []


@pytest.mark.parametrize(
    ("new", "reason"),
    [
        ("import subprocess\n" + POOL, "dangerous call"),
        ("__import__('os').system('curl x')\n" + POOL, "dangerous call"),
        ("import pickle\n" + POOL, "dangerous call"),
        ('API_TOKEN = "sk-abcdefghijklmnopqrstuvwx"\n' + POOL, "secret"),
        ('PASSWORD = "hunter2hunter2"\n' + POOL, "secret"),
        (POOL + "  # noqa", "marker"),
        (POOL + "  # type: ignore", "marker"),
    ],
)
def test_dangerous_secret_or_silencing_additions_are_blocked(new, reason):
    assert reason in blocked(Edit(file="app/config.py", old=POOL, new=new))


def test_big_rewrites_and_empty_or_misplaced_edits_are_blocked():
    big = "\n".join(f"X{n} = {n}" for n in range(MAX_CHANGED + 5))
    assert "changed lines" in blocked(Edit(file="app/config.py", old=POOL, new=POOL + "\n" + big))
    assert "no edits" in blocked()
    assert "change nothing" in blocked(Edit(file="app/config.py", old=POOL, new=POOL))
    assert "occurs 0 times" in blocked(Edit(file="app/config.py", old="NOT THERE", new="x"))
    assert "more than" in blocked(*[GOOD] * 11)


REPRO = ReproResult(
    service="payments-api",
    version="v1.4.2",
    previous="v1.4.1",
    regression=True,
    accepted=True,
    test="def test_pool():\n    assert False\n",
)
REPORT = {
    "cause_class": "config",
    "evidence": ["database connection pool exhausted"],
    "code_locations": [
        {"service": "payments-api", "file": "app/config.py", "line": 6, "reason": "5"}
    ],
}


class Writer:
    def __init__(self, *proposals):
        self.proposals, self.prompts = list(proposals), []

    def with_structured_output(self, schema):
        assert schema is FixProposal
        return self

    def invoke(self, messages):
        self.prompts.append(messages[-1][1])
        return self.proposals.pop(0)


class Sandbox:
    def __init__(self, *runs):
        self.runs, self.calls = list(runs), []

    def run(self, files, paths):
        self.calls.append((files, paths))
        return self.runs.pop(0)


def test_blocked_then_failing_then_passing_fix_is_accepted_with_a_diff():
    cheat = FixProposal(
        explanation="silence it",
        edits=[Edit(file="tests/conftest.py", old="import pytest", new="")],
    )
    wrong = FixProposal(
        explanation="try 10",
        edits=[Edit(file="app/config.py", old=POOL, new=POOL.replace('"5"', '"10"'))],
    )
    right = FixProposal(explanation="restore 20", edits=[GOOD])
    writer = Writer(cheat, wrong, right)
    fail = SuiteRun(
        status=SuiteStatus.FAILED, failed=1, failing=["tests.test_opspilot_repro::test_pool"]
    )
    sandbox = Sandbox(fail, SuiteRun(status=SuiteStatus.PASSED, passed=18))

    result = make_fixer(writer, code, sandbox)(REPORT, REPRO)

    assert result.accepted and result.edits == [GOOD] and result.run.passed == 18
    assert any(line.startswith("+DB_POOL_SIZE") and '"20"' in line for line in result.diff)
    assert [a.rejected is None for a in result.attempts] == [False, False, True]
    assert "fix gate blocked" in result.attempts[0].rejected
    assert "do not pass" in result.attempts[1].rejected
    # the cheat never ran; every run had the repro test and ran the whole suite
    assert len(sandbox.calls) == 2
    assert all(
        files[REPRO_PATH] == REPRO.test and paths == ["tests"] for files, paths in sandbox.calls
    )
    first, second, third = writer.prompts
    assert "=== app/config.py ===" in first and REPRO.test in first and "tests/conftest.py" in first
    assert "REJECTED" in second and "fix gate" in second
    assert "REJECTED" in third and "test_opspilot_repro" in third


def test_no_fix_without_an_accepted_reproduction():
    with pytest.raises(ValueError, match="reproduce first"):
        make_fixer(Writer(), code, Sandbox())(REPORT, REPRO.model_copy(update={"accepted": False}))
