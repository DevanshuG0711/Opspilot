"""Reporter: turns the final free-text answer into a structured IncidentReport."""

from app.agents.prompts import REPORTER_PROMPT
from app.agents.supervisor import Finalize
from app.domain.actions import IncidentReport


def make_reporter(model) -> Finalize:
    """Build the finalize function the supervisor graph calls on the last answer."""
    extractor = model.with_structured_output(IncidentReport)

    def finalize(answer: str) -> dict:
        report: IncidentReport = extractor.invoke(
            [("system", REPORTER_PROMPT), ("human", f"Incident answer:\n{answer}")]
        )
        return report.model_dump(mode="json")  # plain dict ("rollback", not ActionType.ROLLBACK)

    return finalize
