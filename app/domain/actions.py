"""Structured incident report: the machine-readable result of an investigation.

The free-text answer is for humans. This shape is for code: the safety gate (Step 2),
human approval (Step 3) and the executor (Step 4) all read `action`, never the prose.
"""

from enum import StrEnum

from pydantic import BaseModel, Field


class ActionType(StrEnum):
    ROLLBACK = "rollback"  # go back to the previous version of a service
    RESTART = "restart"  # restart a service (clears memory / stuck workers)
    FREE_DISK_SPACE = "free_disk_space"  # delete old logs / temp files on a service
    INVESTIGATE_FURTHER = "investigate_further"  # no write action: a human looks deeper


class ProposedAction(BaseModel):
    type: ActionType
    service: str = Field(description="The service to act on, e.g. payments-api")
    # Required but nullable (no default): strict structured output wants every field present.
    to_version: str | None = Field(
        description="Rollback only: the version to go back to, e.g. v1.4.1. Otherwise null."
    )
    reason: str = Field(description="One sentence: the evidence that justifies this action")


class IncidentReport(BaseModel):
    root_cause_service: str = Field(description="The service whose own fault caused the incident")
    evidence: list[str] = Field(description="Exact values quoted from the answer (codes, errors)")
    action: ProposedAction
