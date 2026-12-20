"""R7d: data shapes for GitHub Actions pipeline-failure handling.

Core rule: separate classification from action.
- Flaky transient failures may be re-run ONLY while `attempt < MAX_ATTEMPTS` (3).
- Real failures (test assertions, syntax/import/type/lint errors) beat flaky hints and never
  waste retries; they route to the R6 fix track when a known service/version can be identified.
- Ambiguous/unknown failures escalate to a human.
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

MAX_ATTEMPTS = 3


class FailureKind(StrEnum):
    FLAKY = "flaky"
    REAL = "real"
    UNKNOWN = "unknown"


class PipelineAction(StrEnum):
    RERUN = "rerun"
    FIX_TRACK = "fix_track"
    ESCALATE = "escalate"
    SKIP = "skip"


class PipelineRun(BaseModel):
    run_id: int
    repo: str
    workflow: str = ""
    head_sha: str = ""
    head_branch: str = ""
    status: str = ""
    conclusion: str | None = None
    attempt: int = 1
    url: str | None = None
    failed_jobs: list[str] = Field(default_factory=list)


class PipelineVerdict(BaseModel):
    kind: FailureKind
    reason: str
    signals: list[str] = Field(default_factory=list)
    service: str | None = None
    version: str | None = None
    code_locations: list[dict[str, Any]] = Field(default_factory=list)


class PipelineDecision(BaseModel):
    run_id: int
    attempt: int
    action: PipelineAction
    verdict: PipelineVerdict
    reason: str
    log_excerpt: str = ""
    rerun_result: dict[str, Any] | None = None
    fix_report: dict[str, Any] | None = None
