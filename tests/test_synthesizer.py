from langchain_core.messages import AIMessage

from app.agents.synthesizer import make_synthesizer
from app.tools.runbook_tools import make_runbook_tools


class FakeRunbooks:
    def __init__(self):
        self.queries = []

    def search(self, query, k=2):
        self.queries.append(query)
        return [{"title": "Slow dependency", "text": "Check latency, then investigate."}]


class ScriptedModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.first_messages = None

    def bind_tools(self, tools):
        self.tool_names = [t.name for t in tools]
        return self

    def invoke(self, messages):
        self.first_messages = self.first_messages or list(messages)
        return self.replies.pop(0)


FINDINGS = [
    {"specialist": "logs", "summary": "orders-api: status 504, payments call timed out"},
    {"specialist": "metrics", "summary": "payments-api: avg_latency_ms 2507.5"},
    {"specialist": "deploys", "summary": "payments-api: v1.4.2 shrank DB pool"},
]


def test_synthesizer_reads_every_finding_uses_runbooks_and_returns_text():
    runbooks = FakeRunbooks()
    model = ScriptedModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "search_runbooks", "args": {"query": "slow dependency"}, "id": "c1"}
                ],
            ),
            AIMessage(content="1) payments-api 2) 504, latency_ms 2507.5 3) investigate"),
        ]
    )
    synthesize = make_synthesizer(model, make_runbook_tools(runbooks))

    answer = synthesize("orders-api 504 on every request", FINDINGS)

    assert model.tool_names == ["search_runbooks"]  # its only tool
    human = model.first_messages[1].content
    assert "orders-api 504 on every request" in human
    for f in FINDINGS:
        assert f["summary"] in human
    assert runbooks.queries == ["slow dependency"]
    assert answer.startswith("1) payments-api")
