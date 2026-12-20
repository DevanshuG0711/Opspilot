"""R7b: data shapes for incident postmortems.

Core rule: facts and narrative stay SEPARATE. `PostmortemFacts` is built strictly by plain
Python from saved OpsPilot records (no LLM). `PostmortemNarrative` is the optional LLM
explanation, always clearly labeled as AI-generated and never allowed to overwrite facts.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class TimelineEvent(BaseModel):
    at: datetime
    source: str  # telemetry | deploy_guard | incident | approval | execution | code_fix | fix_loop
    label: str
    detail: str = ""


class PostmortemFacts(BaseModel):
    incident_id: str
    status: str
    services: list[str]
    first_seen: datetime
    last_seen: datetime
    opened_at: datetime
    resolved_at: datetime | None = None
    duration_minutes: float | None = None  # first_seen -> resolved_at
    time_to_detect_minutes: float | None = None  # first_seen -> opened_at
    time_to_approval_minutes: float | None = None  # opened_at -> approval.at
    time_to_recovery_minutes: float | None = None  # first_seen -> execution finished_at
    paging_problems: list[dict] = Field(default_factory=list)
    deploy_guard: list[dict] = Field(default_factory=list)
    root_cause_service: str | None = None
    cause_class: str | None = None
    change_code: bool | None = None
    code_locations: list[dict] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    action: dict | None = None
    gate: dict | None = None
    approval: dict | None = None
    execution: dict | None = None
    execution_started_at: datetime | None = None
    execution_finished_at: datetime | None = None
    code_fix: dict | None = None
    fix_loop: dict | None = None
    timeline: list[TimelineEvent] = Field(default_factory=list)


class PostmortemNarrative(BaseModel):
    """Structured LLM explanation written ONLY from PostmortemFacts."""

    summary: str = Field(description="Two to three plain sentences summarizing the incident")
    what_happened: str = Field(description="Concise description of user impact and detection")
    why_it_happened: str = Field(description="Explanation of root cause based strictly on facts")
    how_it_was_fixed: str = Field(
        description="Mitigation and any code-fix status supported by the facts"
    )
    follow_ups: list[str] = Field(
        default_factory=list,
        description="At most 5 concrete follow-up actions grounded in the facts",
    )


class Postmortem(BaseModel):
    incident_id: str
    generated_at: datetime
    facts: PostmortemFacts
    narrative: PostmortemNarrative | None = None
    narrative_model: str | None = None
    narrative_note: str
