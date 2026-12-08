"""Synthesizer: turns the specialists' findings into one final answer."""

from app.agents.prompts import SYNTHESIZER_PROMPT
from app.agents.supervisor import Finding, Synthesize
from app.agents.tool_agent import build_agent


def format_findings(alert: str, findings: list[Finding]) -> str:
    parts = [f"Alert:\n{alert}"]
    for f in findings:
        parts.append(f"Findings from the {f['specialist']} specialist:\n{f['summary']}")
    return "\n\n".join(parts)


def make_synthesizer(model, runbook_tools: list, max_steps: int = 4) -> Synthesize:
    """Build the synthesize function the supervisor graph calls once, after all specialists."""

    def synthesize(alert: str, findings: list[Finding]) -> str:
        agent = build_agent(model, runbook_tools, max_steps=max_steps)
        result = agent.invoke(
            {
                "messages": [
                    ("system", SYNTHESIZER_PROMPT),
                    ("human", format_findings(alert, findings)),
                ],
                "steps": 0,
            }
        )
        return result["messages"][-1].text

    return synthesize
