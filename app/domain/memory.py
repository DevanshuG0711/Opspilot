"""R7c: data shapes for incident memory.

Past incidents are stored strictly as compact structured facts (`MemoryEntry`), never raw log
lines or `Problem.sample` text, so an attacker-controlled log line cannot persist into future
investigations. Memory is always read-only data; current evidence and the safety gate win.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class MemoryEntry(BaseModel):
    incident_id: str
    problem_keys: list[str] = Field(default_factory=list)  # exact Problem.key values
    services: list[str] = Field(default_factory=list)
    root_cause_service: str | None = None
    cause_class: str | None = None
    change_code: bool | None = None
    action_type: str | None = None
    action_service: str | None = None
    to_version: str | None = None
    approved: bool | None = None
    verified: bool | None = None
    fix_loop_stage: str | None = None
    summary_text: str  # deterministic text from structured fields only (safe to embed)
    resolved_at: datetime | None = None


class MemoryMatch(BaseModel):
    entry: MemoryEntry
    match: Literal["exact", "vector"]
    score: float
