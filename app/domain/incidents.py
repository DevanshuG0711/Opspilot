"""An incident = one story users felt: related problems on services that call each other."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from app.domain.problems import Decision, Triaged


class Incident(BaseModel):
    services: list[str]  # sorted
    problems: list[Triaged]  # paging ones first, then the watched ones (evidence)
    first_seen: datetime
    last_seen: datetime

    @property
    def paging(self) -> list[Triaged]:
        return [t for t in self.problems if t.decision == Decision.PAGE]


class IncidentStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


class IncidentRecord(Incident):
    """An incident as OpsPilot tracks it across watch cycles (stored in Postgres)."""

    id: str  # e.g. inc-20261214-0612-3f9a; also the investigation's thread id
    status: IncidentStatus = IncidentStatus.OPEN
    opened_at: datetime
    resolved_at: datetime | None = None
    thread_id: str | None = None  # set once an investigation was started for it
    fix_loop: dict | None = None  # R6f: where the code fix is (services/fix_loop.py)
    postmortem: dict | None = None  # R7b: facts + optional AI explanation (services/postmortem.py)
