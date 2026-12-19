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
from app.agents.reproduce import REPRO_PATH, make_reproducer
from app.core.config import get_settings
from app.evals.fix_grading import grade_fix, grade_repro, load_spec, saved_code_report

parser = argparse.ArgumentParser()
parser.add_argument("scenario")
parser.add_argument("--report", help="a saved benchmark file with code reports")
args = parser.parse_args()


if not docker_available():
    sys.exit("Docker is not running: start Docker Desktop")
found = saved_code_report(args.scenario, args.report)
if found is None:
    sys.exit(f"no saved code report for {args.scenario}: run run_benchmark.py multi --code")
report, source = found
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

fix = None
key = load_spec(Path("data/acceptance") / args.scenario)  # grading only: OpsPilot never sees it
repro_grade = grade_repro(code, sandbox, key[0], result) if key and result.accepted else None
if repro_grade is not None:
    print(f"GRADE repro: passes once fixed (hidden reference fix): {repro_grade}")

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
fix_grade = grade_fix(code, sandbox, *key, result, fix) if key and fix and fix.accepted else None
if fix_grade is not None:
    print(f"GRADE fix: hidden acceptance test passes on OpsPilot's fix: {fix_grade}")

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
