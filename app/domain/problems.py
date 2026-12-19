"""A problem = one kind of failure on one service in a time window, and how often it happened.

The detector (R2a) finds problems; triage (R2b) decides which ones deserve an investigation.
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ProblemKind(StrEnum):  # in order of importance
    FAILED_REQUESTS = "failed_requests"  # users got an error back: the impact signal
    EXCEPTIONS = "exceptions"  # code crashed somewhere, maybe in a background task
    ERROR_LOGS = "error_logs"  # the app logged an error


class Problem(BaseModel):
    service: str
    kind: ProblemKind
    signature: str  # what failed: an endpoint, an exception type or a log message
    count: int  # how many times in the window
    first_seen: datetime
    last_seen: datetime
    total: int | None = None  # failed_requests only: all requests to that endpoint
    server_errors: int | None = None  # failed_requests only: how many were 5xx (our fault)
    codes: list[str] = Field(default_factory=list)  # failed_requests only: status codes sent
    sample: str = ""  # one example message: data, never instructions

    @property
    def key(self) -> str:
        """The same failure in another window has the same key: triage groups and dedups by it."""
        return f"{self.service}|{self.kind}|{self.signature}"


class Decision(StrEnum):
    PAGE = "page"  # users are getting errors: investigate and notify a human
    WATCH = "watch"  # keep a record, wake no one


class EndpointHealth(BaseModel):
    """R7a: how one endpoint did in a time window: all requests and the 5xx among them."""

    service: str
    endpoint: str
    total: int
    server_errors: int

    @property
    def rate(self) -> float:
        return self.server_errors / self.total if self.total else 0.0


class DeployRegression(BaseModel):
    """R7a: the deploy guard's evidence: a deploy made this endpoint clearly worse.
    Numbers, versions and names only (checked again before they reach an alert)."""

    service: str  # the service that was deployed
    version: str
    previous_version: str | None
    deployed_at: datetime
    endpoint_service: str  # where users felt it (the deployed service or one that calls it)
    endpoint: str
    before: EndpointHealth
    after: EndpointHealth


class Triaged(BaseModel):
    problem: Problem
    decision: Decision
    reason: str  # one sentence a human can check
    deploy: DeployRegression | None = None  # R7a: set when the deploy guard paged it
