from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from app.agents.specialists import SPECIALIST_TOOLS, make_specialist_runner


@tool
def get_logs(service: str) -> str:
    """Fake logs."""
    return f"{service}: 504 timed out"


@tool
def get_metrics(service: str) -> str:
    """Fake metrics."""
    return f"{service}: avg_latency_ms 5000"


@tool
def get_deploys(service: str) -> str:
    """Fake deploys."""
    return f"{service}: v1.4.2"


ALL_TOOLS = [get_logs, get_metrics, get_deploys]


class RecordingModel:
    """Remembers which tools it was given and the system prompt; answers straight away."""

    def __init__(self):
        self.bound = []
        self.system_prompts = []

    def bind_tools(self, tools):
        self.bound.append([t.name for t in tools])
        return self

    def invoke(self, messages):
        self.system_prompts.append(messages[0].content)
        return AIMessage(content="- payments-api: 504 timed out")


def test_each_specialist_gets_only_its_own_tool():
    model = RecordingModel()
    run = make_specialist_runner(model, ALL_TOOLS, services=["orders-api", "payments-api"])
    for name in SPECIALIST_TOOLS:
        run(name, "orders-api 504")
    assert model.bound == [["get_logs"], ["get_metrics"], ["get_deploys"]]


def test_prompt_lists_every_service_and_returns_the_final_text():
    model = RecordingModel()
    run = make_specialist_runner(model, ALL_TOOLS, services=["orders-api", "payments-api"])
    summary = run("logs", "orders-api 504")
    assert "orders-api, payments-api" in model.system_prompts[0]
    assert "logs specialist" in model.system_prompts[0]
    assert summary == "- payments-api: 504 timed out"
