"""R6a: prove the test data is right, before any agent writes a fix.

1. The customer's own tests pass on EVERY release (like real CI, they missed the problems).
2. Each hidden acceptance test (data/acceptance/<scenario>) FAILS on the running release with
   a real test failure (not an import or collection error)...
3. ...and PASSES, with the customer's tests too, once the reference fix is applied.

Usage:
    python scripts/check_customer_tests.py --python <interpreter with the customer's deps>
The customer code has its own `app` package and dependencies (redis, psycopg...), so it runs
in a separate interpreter, in a temporary copy, never inside OpsPilot's own process.
R6b replaces the interpreter with the Docker sandbox.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from app.domain.fixes import Edit, apply_edits

CODE = Path("data/customer_code")
ACCEPTANCE = Path("data/acceptance")


def copy_release(service: str, version: str, target: Path) -> Path:
    folder = target / f"{service}-{version}"
    shutil.copytree(CODE / service / version, folder)
    return folder


def pytest(python: str, folder: Path, *paths: str) -> tuple[int, str]:
    run = subprocess.run(
        [python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rfE", *paths],
        cwd=folder,  # `python -m` puts this folder first: the customer's `app`, never ours
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    lines = (run.stdout + run.stderr).strip().splitlines()
    return run.returncode, lines[-1] if lines else ""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", default=sys.executable)
    python = parser.parse_args().python
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for release in sorted(p for p in CODE.glob("*/*") if p.is_dir()):
            service, version = release.parent.name, release.name
            code, summary = pytest(python, copy_release(service, version, work / "own"), "tests")
            print(f"own tests  {service} {version}: {summary}")
            if code != 0:
                problems.append(f"{service} {version}: own tests do not pass")

        for case in sorted(p for p in ACCEPTANCE.iterdir() if p.is_dir()):
            spec = json.loads((case / "acceptance.json").read_text(encoding="utf-8"))
            service, version = spec["service"], spec["version"]

            broken = copy_release(service, version, work / f"broken-{case.name}")
            shutil.copy(case / "test_acceptance.py", broken / "test_acceptance.py")
            code, summary = pytest(python, broken, "test_acceptance.py")
            print(f"acceptance {case.name} on {version} as released: {summary}")
            if code != 1 or " error" in summary:  # 1 = tests ran and failed
                problems.append(f"{case.name}: acceptance test does not fail cleanly as released")

            fixed = copy_release(service, version, work / f"fixed-{case.name}")
            files = {
                p.relative_to(fixed).as_posix(): p.read_text(encoding="utf-8")
                for p in fixed.rglob("*.py")
            }
            edits = [Edit(**e) for e in spec["reference_fix"]]
            for path, text in apply_edits(files, edits).items():
                (fixed / path).write_text(text, encoding="utf-8", newline="\n")
            shutil.copy(case / "test_acceptance.py", fixed / "test_acceptance.py")
            code, summary = pytest(python, fixed, "tests", "test_acceptance.py")
            print(f"acceptance {case.name} with reference fix:   {summary}")
            if code != 0:
                problems.append(f"{case.name}: reference fix does not pass")

    print("\nOK: test data is sound" if not problems else "\nPROBLEMS:\n- " + "\n- ".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
