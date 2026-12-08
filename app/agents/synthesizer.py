"""Synthesizer: turns the specialists' findings into one final answer."""

from app.agents.prompts import SYNTHESIZER_PROMPT
from app.agents.supervisor import Finding, Synthesize
from app.agents.tool_agent import build_agent


def format_findings(alert: str, findings: list[Finding]) -> str:
    """Alert + every finding as plain text. Shared by the synthesizer and the critic."""
    parts = [f"Alert:\n{alert}"]
    for f in findings:
        if f.get("question"):
            head = f"Follow-up from the {f['specialist']} specialist (asked: {f['question']}):"
        else:
            head = f"Findings from the {f['specialist']} specialist:"
        parts.append(f"{head}\n{f['summary']}")
    return "\n\n".join(parts)


def make_synthesizer(model, runbook_tools: list, max_steps: int = 4) -> Synthesize:
    """Build the synthesize function the supervisor graph calls after the specialists."""

    def synthesize(alert: str, findings: list[Finding], feedback: str = "") -> str:
        task = format_findings(alert, findings)
        if feedback:  # the critic rejected the previous draft
            task += f"\n\nReviewer feedback on your previous answer, fix all of it:\n{feedback}"
        agent = build_agent(model, runbook_tools, max_steps=max_steps)
        result = agent.invoke(
            {"messages": [("system", SYNTHESIZER_PROMPT), ("human", task)], "steps": 0}
        )
        return result["messages"][-1].text

    return synthesize
