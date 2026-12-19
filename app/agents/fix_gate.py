"""R6d: the fix gate. Plain rules, no LLM: a model can be talked into anything, an `if` cannot.

The easiest way to turn red tests green is to weaken the tests or the checks, so a proposed
fix is blocked BEFORE it runs anywhere when it:
- touches anything but the service's own Python source (no tests, no conftest, no
  requirements, CI, Docker or config files: no new dependencies, no pipeline changes);
- changes more than MAX_CHANGED lines (a fix for one incident is small; big rewrites go to a
  human in the normal way);
- removes error handling (a `raise`, `except` or `assert` line), or adds test-skipping or
  lint-silencing markers;
- adds dangerous calls (processes, eval/exec, dynamic imports, pickle, raw sockets);
- adds something that looks like a secret.
Every reason is returned, so the LLM (or the human) sees all of them at once.
"""

import re

from app.domain.code import allowed_path
from app.domain.fixes import Edit, apply_edits, changed_lines, unified_diff

MAX_EDITS = 10
MAX_CHANGED = 40
PROTECTED_NAMES = {"conftest.py", "setup.py", "noxfile.py", "manage.py"}
REMOVED_CHECKS = re.compile(r"^\s*(raise\b|except\b|assert\b)")
ADDED_MARKERS = re.compile(r"pytest|\bskip\b|xfail|#\s*noqa|type:\s*ignore|pragma:\s*no\s*cover")
DANGEROUS = re.compile(
    r"\bsubprocess\b|\bos\.(system|popen|exec\w*|spawn\w*|fork)\b|\beval\(|\bexec\(|"
    r"__import__|\bimportlib\b|\bpickle\b|\bmarshal\b|\bsocket\b|\bctypes\b"
)
SECRET = re.compile(
    r"(?i)(password|passwd|secret|api_?key|token)\s*[:=]\s*['\"][^'\"]{6,}['\"]|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY|github_pat_|ghp_[A-Za-z0-9]{20}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20}"
)


def source_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        allowed_path(path)
        and path.endswith(".py")
        and not path.startswith("tests/")
        and "/tests/" not in path
        and not name.startswith("test_")
        and name not in PROTECTED_NAMES
    )


def check_fix(files: dict[str, str], edits: list[Edit]) -> tuple[list[str], dict[str, str] | None]:
    """(reasons, fixed files). No reasons = the fix may be tested in the sandbox."""
    if not edits:
        return ["the fix has no edits"], None
    if len(edits) > MAX_EDITS:
        return [f"more than {MAX_EDITS} edits"], None
    reasons = [
        f"{e.file}: only the service's own Python source may change (not tests, config, "
        "requirements, CI or Docker files)"
        for e in edits
        if not source_file(e.file)
    ]
    if reasons:
        return sorted(set(reasons)), None
    try:
        fixed = apply_edits(files, edits)
    except ValueError as exc:
        return [str(exc)], None

    added, removed = changed_lines(unified_diff(files, fixed))
    if not added and not removed:
        reasons.append("the edits change nothing")
    if len(added) + len(removed) > MAX_CHANGED:
        reasons.append(f"{len(added) + len(removed)} changed lines, at most {MAX_CHANGED}")
    gone = [line for line in removed if REMOVED_CHECKS.match(line)]
    if len(gone) > sum(1 for line in added if REMOVED_CHECKS.match(line)):  # changed != removed
        reasons.append(f"removes error handling: {gone[0].strip()[:80]}")
    for line in added:
        if ADDED_MARKERS.search(line):
            reasons.append(f"adds a test or lint marker: {line.strip()[:80]}")
        if DANGEROUS.search(line):
            reasons.append(f"adds a dangerous call: {line.strip()[:80]}")
        if SECRET.search(line):
            reasons.append("adds something that looks like a secret")
    return reasons, (None if reasons else fixed)
