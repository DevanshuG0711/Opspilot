"""Code fixes (R6): a fix is a list of search/replace edits on the files of one release.

Edits are applied by plain code, never by the LLM: each `old` text must occur exactly once in
its file (so an edit cannot land somewhere unexpected), and only allowed source paths of the
release can be changed.
"""

import difflib
from enum import StrEnum

from pydantic import BaseModel, Field

from app.domain.code import allowed_path


class Edit(BaseModel):
    file: str = Field(description="relative path of an existing file, e.g. app/config.py")
    old: str = Field(description="exact text to replace; must occur exactly once in the file")
    new: str = Field(description="the replacement text")


def apply_edits(files: dict[str, str], edits: list[Edit]) -> dict[str, str]:
    """Return a copy of `files` (path -> text) with every edit applied, in order."""
    changed = dict(files)
    for n, edit in enumerate(edits, start=1):
        if not allowed_path(edit.file):
            raise ValueError(f"edit {n}: path not allowed: {edit.file!r}")
        if edit.file not in changed:
            raise ValueError(f"edit {n}: no file {edit.file!r} in this release")
        if not edit.old:
            raise ValueError(f"edit {n}: old text is empty")
        found = changed[edit.file].count(edit.old)
        if found != 1:
            raise ValueError(f"edit {n}: old text occurs {found} times in {edit.file}, not once")
        changed[edit.file] = changed[edit.file].replace(edit.old, edit.new)
    return changed


class SuiteStatus(StrEnum):
    PASSED = "passed"  # every test ran and passed
    FAILED = "failed"  # tests ran; at least one failed (and none errored)
    ERROR = "error"  # could not run cleanly: import/collection error, crash, killed, no tests
    TIMEOUT = "timeout"


class SuiteRun(BaseModel):
    """What one test run in the sandbox showed. `output` is the tail of pytest's output: text the
    customer's code and tests printed, so it is data, never instructions."""

    status: SuiteStatus
    passed: int = 0
    failed: int = 0
    errors: int = 0
    failing: list[str] = Field(default_factory=list)  # ids of failed/errored tests (max 20)
    messages: dict[str, str] = Field(default_factory=dict)  # failing id -> first message line
    output: str = ""


# How a test that really checks something fails: `assert x`, AssertionError, or pytest's own
# "Failed: DID NOT RAISE" (pytest.raises). Anything else (AttributeError, ImportError...) means
# the test itself is broken: it proves nothing about the problem.
ASSERTION_STARTS = ("assert ", "AssertionError", "Failed: ")


def is_assertion(message: str) -> bool:
    return message.startswith(ASSERTION_STARTS)


class ReproTest(BaseModel):
    """What the LLM hands in when asked to reproduce a problem (R6c)."""

    explanation: str = Field(
        description="one or two sentences: what the test checks and why it fails today"
    )
    content: str = Field(description="the complete Python test file (pytest)")


class FixProposal(BaseModel):
    """What the LLM hands in when asked to fix a reproduced problem (R6d)."""

    explanation: str = Field(
        description="two or three sentences: the cause and how the edits fix it"
    )
    edits: list[Edit] = Field(description="search/replace edits on the release's source files")


def unified_diff(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Unified diff (3 lines of context) of every file that changed between two file sets."""
    lines: list[str] = []
    for path in sorted(set(before) | set(after)):
        old, new = before.get(path, ""), after.get(path, "")
        if old != new:
            lines += difflib.unified_diff(
                old.splitlines(), new.splitlines(), f"a/{path}", f"b/{path}", lineterm=""
            )
    return lines


def changed_lines(diff: list[str]) -> tuple[list[str], list[str]]:
    """(added, removed) code lines of a unified diff, without the +/- marks."""
    added = [line[1:] for line in diff if line.startswith("+") and not line.startswith("+++")]
    removed = [line[1:] for line in diff if line.startswith("-") and not line.startswith("---")]
    return added, removed


def fix_thread(incident_id: str) -> str:
    """R6e: the code-fix graph's thread, next to the investigation's (thread = incident id)."""
    return f"{incident_id}-fix"
