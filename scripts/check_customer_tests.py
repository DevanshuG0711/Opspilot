"""R6a/R6b: prove the test data is right, before any agent writes a fix.

1. The customer's own tests pass on EVERY release (like real CI, they missed the problems).
2. Each hidden acceptance test (data/acceptance/<scenario>) FAILS on the running release with
   a real test failure (not an import or collection error)...
3. ...and PASSES, with the customer's tests too, once the reference fix is applied.

Usage:
    python scripts/check_customer_tests.py              # in the Docker sandbox (R6b)
    python scripts/check_customer_tests.py --python X   # local interpreter X, NO isolation
The customer code has its own `app` package and dependencies (redis, psycopg...), so it never
runs inside OpsPilot's own process.
"""

import argparse
import json
import sys
import time
from pathlib import Path

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.sandbox.docker import DockerSandbox, docker_available
from app.adapters.sandbox.local import LocalPythonRunner
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.domain.fixes import Edit, SuiteRun, SuiteStatus, apply_edits

CODE = Path("data/customer_code")
ACCEPTANCE = Path("data/acceptance")


def show(run: SuiteRun) -> str:
    return f"{run.status} ({run.passed} passed, {run.failed} failed, {run.errors} errors)"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", help="run with this interpreter instead of Docker")
    args = parser.parse_args()
    if args.python:
        sandbox, where = LocalPythonRunner(args.python), f"local {args.python} (no isolation)"
    elif docker_available():
        sandbox, where = DockerSandbox(), "Docker sandbox"
    else:
        sys.exit("Docker is not running: start Docker Desktop, or pass --python")
    print(f"running in: {where}")
    code = LocalCodeSnapshots(CODE, KNOWN_SERVICES)

    def release(service: str, version: str) -> dict[str, str]:
        return {path: code.text(service, version, path) for path in code.files(service, version)}

    problems = []
    for folder in sorted(p for p in CODE.glob("*/*") if p.is_dir()):
        service, version = folder.parent.name, folder.name
        start = time.monotonic()
        run = sandbox.run(release(service, version), ["tests"])
        print(f"own tests  {service} {version}: {show(run)} in {time.monotonic() - start:.0f} s")
        if run.status != SuiteStatus.PASSED:
            problems.append(f"{service} {version}: own tests do not pass\n{run.output[-800:]}")

    for case in sorted(p for p in ACCEPTANCE.iterdir() if p.is_dir()):
        spec = json.loads((case / "acceptance.json").read_text(encoding="utf-8"))
        files = release(spec["service"], spec["version"])
        hidden = {"test_acceptance.py": (case / "test_acceptance.py").read_text(encoding="utf-8")}

        run = sandbox.run(files | hidden, ["test_acceptance.py"])
        print(f"acceptance {case.name} as released:     {show(run)}")
        if run.status != SuiteStatus.FAILED:  # must fail as a test, not crash
            problems.append(f"{case.name}: acceptance test does not fail cleanly as released")

        fixed = apply_edits(files, [Edit(**e) for e in spec["reference_fix"]])
        run = sandbox.run(fixed | hidden, ["tests", "test_acceptance.py"])
        print(f"acceptance {case.name} with reference fix: {show(run)}")
        if run.status != SuiteStatus.PASSED:
            problems.append(f"{case.name}: reference fix does not pass\n{run.output[-800:]}")

    print("\nOK: test data is sound" if not problems else "\nPROBLEMS:\n- " + "\n- ".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
