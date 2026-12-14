"""An incident = one story users felt: related problems on services that call each other."""

from datetime import datetime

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
