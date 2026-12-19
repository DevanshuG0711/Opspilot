"""Shared by the test runners (R6b): put a release on disk, check what pytest may run, and read
pytest's JUnit XML report into a SuiteRun."""

import os
import re
import stat
from pathlib import Path
from xml.etree import ElementTree

from app.domain.code import allowed_path
from app.domain.fixes import SuiteRun, SuiteStatus

# what pytest may be asked to run: plain relative paths, never an option (a leading "-")
RUN_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}$")
OUTPUT_CHARS = 4000
MAX_FAILING = 20


def check_paths(paths: list[str]) -> list[str]:
    if not paths:
        raise ValueError("nothing to run")
    for path in paths:
        if not RUN_PATH.match(path) or ".." in path.split("/"):
            raise ValueError(f"not a test path: {path!r}")
    return list(paths)


def write_release(files: dict[str, str], folder: Path) -> None:
    """Write the release's files; only plain relative source paths (no .env, no '..')."""
    for path, text in files.items():
        if not allowed_path(path):
            raise ValueError(f"path not allowed in a release: {path!r}")
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")


def make_out_dir(folder: Path) -> Path:
    out = folder / "out"
    out.mkdir()
    # the sandbox user (uid 10001) must be able to write its report here on Linux hosts too
    os.chmod(out, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
    return out


def tail(text: str) -> str:
    return text[-OUTPUT_CHARS:]


def read_report(exit_code: int, report: Path, output: str) -> SuiteRun:
    """pytest exit codes: 0 all passed, 1 some failed, 2 interrupted (collection error), 3
    internal error, 4 usage error, 5 no tests collected; other = killed (137 = out of memory)."""
    passed = failed = errors = 0
    failing: list[str] = []
    messages: dict[str, str] = {}
    if report.is_file():
        for case in ElementTree.parse(report).getroot().iter("testcase"):
            name = f"{case.get('classname', '')}::{case.get('name', '')}"
            problem = case.find("failure")
            if problem is None:
                problem = case.find("error")
            if problem is not None:
                if problem.tag == "failure":
                    failed += 1
                else:
                    errors += 1
                failing.append(name)
                lines = (problem.get("message") or "").strip().splitlines()
                messages[name] = lines[0][:300] if lines else ""
            elif case.find("skipped") is None:
                passed += 1
    if exit_code == 0 and passed and not (failed or errors):
        status = SuiteStatus.PASSED
    elif exit_code == 1 and failed and not errors:
        status = SuiteStatus.FAILED
    else:
        status = SuiteStatus.ERROR
        if exit_code == 137:
            output += "\n[sandbox] killed: out of memory or stopped"
    return SuiteRun(
        status=status,
        passed=passed,
        failed=failed,
        errors=errors,
        failing=failing[:MAX_FAILING],
        messages={k: v for k, v in messages.items() if k in failing[:MAX_FAILING]},
        output=tail(output),
    )
