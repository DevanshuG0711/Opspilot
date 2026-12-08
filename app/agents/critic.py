"""Critic: reviews a draft answer against the findings and returns a structured verdict."""

from pydantic import BaseModel, Field

from app.agents.prompts import CRITIC_PROMPT
from app.agents.supervisor import Critique, Finding, Verdict
from app.agents.synthesizer import format_findings


class FollowUpRequest(BaseModel):
    specialist: str = Field(description="Which specialist to ask: logs, metrics or deploys")
    question: str = Field(description="One concrete question it can answer with its own data")


class CriticVerdict(BaseModel):
    """The schema the model must fill in (structured output), instead of free text."""

    approved: bool = Field(description="True only if the draft passes every check")
    feedback: str = Field(description="Short, specific fixes for the next draft; empty if approved")
    follow_ups: list[FollowUpRequest] = Field(
        description="Extra evidence to collect before redrafting; usually empty"
    )


def make_critic(model) -> Critique:
    """Build the critique function the supervisor graph calls after each draft."""
    reviewer = model.with_structured_output(CriticVerdict)

    def critique(alert: str, findings: list[Finding], answer: str) -> Verdict:
        task = f"{format_findings(alert, findings)}\n\nDraft answer to review:\n{answer}"
        verdict: CriticVerdict = reviewer.invoke([("system", CRITIC_PROMPT), ("human", task)])
        return verdict.model_dump()  # plain dict: easy to checkpoint and route on

    return critique
