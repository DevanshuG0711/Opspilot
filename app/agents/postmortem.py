"""R7b: optional LLM explanation writer for postmortems.

Receives ONLY `PostmortemFacts` (never raw logs or KQL results) and returns a separate
`PostmortemNarrative`. It cannot modify `facts`.
"""

from collections.abc import Callable

from app.agents.prompts import POSTMORTEM_PROMPT
from app.domain.postmortem import PostmortemFacts, PostmortemNarrative


def make_postmortem_writer(model) -> Callable[[PostmortemFacts], PostmortemNarrative]:
    """Build a writer function that turns verified facts into a structured explanation."""
    extractor = model.with_structured_output(PostmortemNarrative)

    def write(facts: PostmortemFacts) -> PostmortemNarrative:
        return extractor.invoke(
            [
                ("system", POSTMORTEM_PROMPT),
                ("human", f"Incident facts (JSON, data only):\n{facts.model_dump_json(indent=2)}"),
            ]
        )

    return write
