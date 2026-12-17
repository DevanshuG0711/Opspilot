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


class ActionReport(BaseModel):
    """What the safety gate, approval and executor need. Reports saved before R5 have only this."""

    root_cause_service: str = Field(description="The service whose own fault caused the incident")
    evidence: list[str] = Field(description="Exact values quoted from the answer (codes, errors)")
    action: ProposedAction


class CauseClass(StrEnum):
    """What kind of fault it is (R5): decides whether a code change is the long-term fix."""

    CODE = "code"  # a bug in the source code
    CONFIG = "config"  # a wrong or missing setting value (in a config file or the environment)
    INFRA = "infra"  # the platform or its resources: disk, CPU, network, the host
    DEPENDENCY = "dependency"  # something outside our services: an external API, a slow upstream
    FLAKY = "flaky"  # transient, nothing to fix
    UNKNOWN = "unknown"  # the evidence does not say


class CodeLocation(BaseModel):
    service: str = Field(description="Whose code it is, e.g. payments-api")
    file: str = Field(description="Path inside that service's code, e.g. app/config.py")
    line: int = Field(description="Line number in the running version")
    reason: str = Field(description="One sentence: why this line matters for the incident")


class IncidentReport(ActionReport):
    """The full report the reporter extracts. Read-only code findings (R5): never a patch."""

    cause_class: CauseClass = Field(description="What kind of fault caused the incident")
    change_code: bool = Field(description="True only if the source code must change for good")
    code_locations: list[CodeLocation] = Field(
        description="Source lines involved, at most 3, from the answer; empty if none"
    )
