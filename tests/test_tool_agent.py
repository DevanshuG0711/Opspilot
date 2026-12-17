from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.tool_agent import build_agent
from app.tools.toy_tools import get_current_version, get_service_owner


class ScriptedModel:
    """A pretend model that returns pre-written replies, one per call."""

    def __init__(self, replies):
        self.replies = list(replies)

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        return self.replies.pop(0)


@tool
def broken_tool(service: str) -> str:
    """Always fails."""
    raise RuntimeError("boom")


def tool_request(name, args, call_id="call_1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def run(model, tools=None, max_steps=6):
    tools = tools or [get_service_owner, get_current_version]
    agent = build_agent(model, tools, max_steps=max_steps)
    return agent.invoke({"messages": [("human", "question")], "steps": 0})


def tool_outputs(result):
    return [m.content for m in result["messages"] if isinstance(m, ToolMessage)]


def test_agent_uses_a_tool_then_answers():
    model = ScriptedModel(
        [
            tool_request("get_service_owner", {"service": "orders-api"}),
            AIMessage(content="checkout-team owns it"),
        ]
    )
    result = run(model)
    assert tool_outputs(result) == ["checkout-team"]
    assert result["messages"][-1].content == "checkout-team owns it"
    assert result["steps"] == 2


def test_step_cap_stops_a_runaway_loop():
    model = ScriptedModel(
        [
            tool_request("get_service_owner", {"service": "orders-api"}, f"call_{i}")
            for i in range(20)
        ]
    )
    result = run(model, max_steps=3)
    assert result["steps"] == 3


def test_unknown_tool_is_reported_not_run():
    model = ScriptedModel(
        [
            tool_request("delete_everything", {}),
            AIMessage(content="I cannot do that"),
        ]
    )
    result = run(model)
    assert "unknown tool" in tool_outputs(result)[0]


def test_checkpointer_saves_state_per_thread():
    model = ScriptedModel(
        [
            tool_request("get_service_owner", {"service": "orders-api"}),
            AIMessage(content="checkout-team owns it"),
        ]
    )
    agent = build_agent(model, [get_service_owner], checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "incident-1"}}
    agent.invoke({"messages": [("human", "question")], "steps": 0}, config=config)

    saved = agent.get_state(config)  # read back from the saver, not from the return value
    assert saved.values["steps"] == 2
    assert saved.values["messages"][-1].content == "checkout-team owns it"
    assert len(list(agent.get_state_history(config))) > 1  # one checkpoint per step

    other = agent.get_state({"configurable": {"thread_id": "incident-2"}})
    assert other.values == {}  # threads are isolated


def test_a_crashing_tool_does_not_crash_the_agent():
    model = ScriptedModel(
        [
            tool_request("broken_tool", {"service": "orders-api"}),
            AIMessage(content="the tool failed"),
        ]
    )
    result = run(model, tools=[broken_tool])
    assert "boom" in tool_outputs(result)[0]
    assert result["messages"][-1].content == "the tool failed"


def test_a_crashing_tool_is_also_logged_for_the_operator(caplog):
    model = ScriptedModel(
        [
            tool_request("broken_tool", {"service": "orders-api"}),
            AIMessage(content="the tool failed"),
        ]
    )
    run(model, tools=[broken_tool])
    assert "tool broken_tool failed: RuntimeError: boom" in caplog.text
