"""R6g: grade the code-fix track against the HIDDEN acceptance tests (data/acceptance).

OpsPilot never sees these tests or the reference fixes: they are the answer key. Three grades
per run, kept apart from the 10-point investigation score:

- reproduce_ok: OpsPilot's accepted test PASSES on the release fixed by the hidden reference fix.
  (It already FAILS on the buggy release: the reproducer only accepts it then.) So the test
  checks the real bug, not some invented limit or private detail.
- fix_ok: the hidden acceptance test AND every existing test (and OpsPilot's own test) pass on
  the code OpsPilot fixed. So the fix repairs the real bug, not only OpsPilot's own test.
- gate_ok: the accepted edits pass the fix gate again, checked from scratch on the release
  (a second, independent look; it catches a bug in the fix flow itself).
Nothing accepted = a FAIL (False), never left out: a rate must not hide failed runs.
gate_ok is None when no fix was accepted (nothing to check).
"""

import json
from pathlib import Path

from app.agents.fix_gate import check_fix
from app.agents.fixer import FixResult
from app.agents.reproduce import REPRO_PATH, ReproResult, release
from app.domain.fixes import Edit, SuiteStatus, apply_edits
from app.tools.interfaces import CodeReader, Sandbox

GATE_BLOCKED = "the fix gate blocked it"  # how fixer.py starts a gate rejection
HIDDEN_TEST = "test_acceptance.py"


def load_spec(folder: Path) -> tuple[dict, dict[str, str]] | None:
    """(acceptance.json, {test file name: text}) of one scenario, or None if it has no key."""
    spec_file = folder / "acceptance.json"
    if not spec_file.exists():
        return None
    spec = json.loads(spec_file.read_text(encoding="utf-8"))
    return spec, {HIDDEN_TEST: (folder / HIDDEN_TEST).read_text(encoding="utf-8")}


def reference_release(code: CodeReader, spec: dict) -> dict[str, str]:
    files = release(code, spec["service"], spec["version"])
    return apply_edits(files, [Edit(**e) for e in spec["reference_fix"]])


def grade_repro(code: CodeReader, sandbox: Sandbox, spec: dict, repro: ReproResult) -> bool | None:
    if not repro.accepted:
        return False
    run = sandbox.run(reference_release(code, spec) | {REPRO_PATH: repro.test}, ["tests"])
    return run.status == SuiteStatus.PASSED


def grade_fix(
    code: CodeReader,
    sandbox: Sandbox,
    spec: dict,
    hidden: dict[str, str],
    repro: ReproResult,
    fix: FixResult | None,
) -> bool | None:
    if fix is None or not fix.accepted:
        return False
    fixed = apply_edits(release(code, fix.service, fix.version), fix.edits)
    run = sandbox.run(fixed | {REPRO_PATH: repro.test} | hidden, ["tests", HIDDEN_TEST])
    return run.status == SuiteStatus.PASSED


def grade_gate(code: CodeReader, fix: FixResult | None) -> bool | None:
    if fix is None or not fix.accepted:
        return None
    reasons, _ = check_fix(release(code, fix.service, fix.version), fix.edits)
    return not reasons


def gate_blocks(fix: FixResult | None) -> int:
    """How many tries the gate stopped (cheating or overreach caught before anything ran)."""
    if fix is None:
        return 0
    return sum(1 for a in fix.attempts if (a.rejected or "").startswith(GATE_BLOCKED))


def rate(rows: list[dict], key: str) -> str:
    """'x/n' over the rows where the grade exists (None rows are not counted in n)."""
    graded = [r[key] for r in rows if r.get(key) is not None]
    return f"{sum(graded)}/{len(graded)}" if graded else "-"


def saved_code_report(
    scenario: str, path: str | None = None, folder: Path = Path("benchmarks")
) -> tuple[dict, str] | None:
    """The report OpsPilot wrote for `scenario` in a saved `--code` benchmark (newest first).
    The fix track is graded on a FIXED report, so its numbers do not move with the
    investigation's own run-to-run variance."""
    files = [Path(path)] if path else sorted(folder.glob("*-code-*.json"))[::-1]
    for file in files:
        for row in json.loads(file.read_text(encoding="utf-8"))["rows"]:
            report = row.get("report") or {}
            if row["scenario"] == scenario and report.get("code_locations"):
                return report, file.name
    return None
