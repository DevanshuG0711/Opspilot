"""R6c/R6d: reproduce a scenario's problem with a test, then fix it.

Usage:
    python scripts/run_fix.py <scenario> [--report benchmarks/<file>.json]
The report is the one OpsPilot wrote in a saved `--code` benchmark (newest file by default), so
no new investigation is needed. Tests run in the Docker sandbox. Grading only (OpsPilot never
sees data/acceptance):
  repro grade: the accepted test PASSES on the release with the hidden reference fix;
  fix grade:   the hidden acceptance test PASSES on OpsPilot's fixed code (old tests too).
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.llm.factory import build_chat_model
from app.adapters.sandbox.docker import DockerSandbox, docker_available
from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.agents.fixer import make_fixer
from app.agents.reproduce import REPRO_PATH, make_reproducer, release
from app.core.config import get_settings
from app.domain.fixes import Edit, SuiteStatus, apply_edits

parser = argparse.ArgumentParser()
parser.add_argument("scenario")
parser.add_argument("--report", help="a saved benchmark file with code reports")
args = parser.parse_args()


def saved_report(scenario: str, path: str | None) -> tuple[dict, str]:
    files = [Path(path)] if path else sorted(Path("benchmarks").glob("*-code-*.json"))[::-1]
    for file in files:
        for row in json.loads(file.read_text(encoding="utf-8"))["rows"]:
            report = row.get("report") or {}
            if row["scenario"] == scenario and report.get("code_locations"):
                return report, file.name
    sys.exit(f"no saved code report for {scenario}: run run_benchmark.py multi --code first")


if not docker_available():
    sys.exit("Docker is not running: start Docker Desktop")
report, source = saved_report(args.scenario, args.report)
print(f"report from {source}: {report['cause_class']}, locations", [
    f"{c['service']} {c['file']}:{c['line']}" for c in report["code_locations"]
])  # fmt: skip

code = LocalCodeSnapshots(Path("data/customer_code"), KNOWN_SERVICES)
sandbox = DockerSandbox()
model = build_chat_model(get_settings())
reproduce = make_reproducer(model, code, sandbox, KNOWN_SERVICES)
result = reproduce(report, LocalTelemetry(Path("data/scenarios") / args.scenario))

print(f"\n{result.service} {result.version} (previous {result.previous}),"
      f" regression check: {result.regression}")  # fmt: skip
for n, attempt in enumerate(result.attempts, start=1):
    print(f"try {n}: {'ACCEPTED' if attempt.rejected is None else 'rejected: ' + attempt.rejected}")
if result.accepted:
    print(f"\n--- {REPRO_PATH} ---\n{result.test}")

repro_grade = fix_grade = None
fix = None
spec_file = Path("data/acceptance") / args.scenario / "acceptance.json"
spec = json.loads(spec_file.read_text(encoding="utf-8")) if spec_file.exists() else None
hidden = (
    {"test_acceptance.py": (spec_file.parent / "test_acceptance.py").read_text("utf-8")}
    if spec
    else {}
)
if result.accepted and spec:  # grading only: OpsPilot never sees this
    reference = apply_edits(
        release(code, spec["service"], spec["version"]), [Edit(**e) for e in spec["reference_fix"]]
    )
    run = sandbox.run(reference | {REPRO_PATH: result.test}, ["tests"])
    repro_grade = run.status == SuiteStatus.PASSED
    print(f"GRADE repro: passes once fixed (hidden reference fix): {repro_grade} ({run.status})")

if result.accepted:
    fix = make_fixer(model, code, sandbox)(report, result)
    print()
    for n, attempt in enumerate(fix.attempts, start=1):
        print(
            f"fix try {n}: {'ACCEPTED' if attempt.rejected is None else 'rejected: ' + attempt.rejected}"
        )
    if fix.accepted:
        print(f"\nFIX: {fix.explanation}\n" + "\n".join(fix.diff))
        print(f"sandbox: {fix.run.passed} passed (repro test + every existing test)")
        if spec:
            files = release(code, fix.service, fix.version)
            fixed = apply_edits(files, fix.edits)
            run = sandbox.run(
                fixed | {REPRO_PATH: result.test} | hidden, ["tests", "test_acceptance.py"]
            )
            fix_grade = run.status == SuiteStatus.PASSED
            print(f"GRADE fix: hidden acceptance test passes on OpsPilot's fix: {fix_grade}"
                  f" ({run.status}, failing: {run.failing})")  # fmt: skip

out = Path("logs/fixes")
out.mkdir(parents=True, exist_ok=True)
saved = out / f"{args.scenario}-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
saved.write_text(
    json.dumps(
        {
            "report_from": source,
            "repro": result.model_dump(),
            "fix": fix.model_dump() if fix else None,
            "repro_passes_once_fixed": repro_grade,
            "fix_passes_acceptance": fix_grade,
        },
        indent=2,
    ),
    encoding="utf-8",
)
print(f"saved: {saved}")
