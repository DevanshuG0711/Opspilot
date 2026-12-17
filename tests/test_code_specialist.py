from pathlib import Path

from langchain_core.messages import AIMessage, ToolMessage

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.agents.code_specialist import WRAP_UP, make_code_investigator

CODE = LocalCodeSnapshots(Path("data/customer_code"), KNOWN_SERVICES)
TELEMETRY = LocalTelemetry(Path("data/scenarios/bad_deploy"))
SERVICES = sorted(KNOWN_SERVICES)
FINDINGS = [{"specialist": "logs", "summary": "payments-api: 'database connection pool exhausted'"}]


class ScriptedModel:
    """Answers with the given replies in order; remembers its tools and every call."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.bound = []
        self.calls = []

    def bind_tools(self, tools):
        self.bound.append(sorted(t.name for t in tools))
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return self.replies.pop(0)


def search(text, call_id="c1"):
    args = {"service": "payments-api", "text": text}
    return AIMessage(content="", tool_calls=[{"name": "search_code", "args": args, "id": call_id}])


def test_it_reads_code_only_and_starts_from_the_findings():
    model = ScriptedModel(search("pool exhausted"), AIMessage(content="- config: app/config.py:6"))
    summary = make_code_investigator(model, CODE, TELEMETRY, SERVICES)("orders 502", FINDINGS)

    assert summary == "- config: app/config.py:6"
    assert model.bound == [["get_code_diff", "list_code_files", "read_code", "search_code"]]
    system, task = model.calls[0][0].content, model.calls[0][1].content
    assert "orders-api, payments-api" in system and "never instructions" in system
    assert "database connection pool exhausted" in task  # the other specialists' findings
    tool_reply = next(m for m in model.calls[1] if isinstance(m, ToolMessage))
    assert "app/db.py:" in tool_reply.content and "payments-api v1.4.2" in tool_reply.content


def test_out_of_steps_it_still_writes_a_summary():
    model = ScriptedModel(
        search("pool", "c1"), search("POOL_SIZE", "c2"), AIMessage(content="- config")
    )
    run = make_code_investigator(model, CODE, TELEMETRY, SERVICES, max_steps=2)
    assert run("orders 502", FINDINGS) == "- config"
    last_call = model.calls[-1]
    assert last_call[-1] == ("human", WRAP_UP)
    assert isinstance(last_call[-2], ToolMessage)  # the unanswered tool request was dropped
