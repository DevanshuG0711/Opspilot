"""Code specialist (R5): reads the running source code, starting from the other findings.

Read-only: its tools can list, search, read and diff code, nothing else. It names the cause
class and "these lines, this reason"; it never writes a patch and never proposes an action.
"""

from app.agents.prompts import CODE_PROMPT
from app.agents.supervisor import Finding, InvestigateCode
from app.agents.synthesizer import format_findings
from app.agents.tool_agent import build_agent
from app.tools.code_tools import make_code_tools
from app.tools.interfaces import CodeReader, TelemetryReader

WRAP_UP = "Stop using tools. Write your bullets now, from what you have already seen."


def make_code_investigator(
    model,
    code: CodeReader,
    telemetry: TelemetryReader,
    services: list[str],
    max_steps: int = 10,
) -> InvestigateCode:
    """Build the investigate_code function the supervisor graph calls after the specialists."""
    prompt = CODE_PROMPT.format(services=", ".join(services))

    def investigate(alert: str, findings: list[Finding]) -> str:
        tools = make_code_tools(code, telemetry)  # fresh line budget for each investigation
        agent = build_agent(model, tools, max_steps=max_steps)
        messages = [("system", prompt), ("human", format_findings(alert, findings))]
        result = agent.invoke({"messages": messages, "steps": 0})
        last = result["messages"][-1]
        if not getattr(last, "tool_calls", None):
            return last.text
        # out of steps mid-way: drop the unanswered tool request and ask for the summary
        return model.invoke([*result["messages"][:-1], ("human", WRAP_UP)]).text

    return investigate
