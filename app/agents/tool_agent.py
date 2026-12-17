import logging
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

log = logging.getLogger(__name__)


class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    steps: int


def build_agent(model, tools, max_steps: int = 6, checkpointer=None):
    """checkpointer: optional LangGraph saver; when given, state is saved after every step."""
    tools_by_name = {t.name: t for t in tools}
    model_with_tools = model.bind_tools(tools)

    def call_model(state: AgentState) -> dict:
        reply = model_with_tools.invoke(state["messages"])
        return {"messages": [reply], "steps": state["steps"] + 1}

    def run_tools(state: AgentState) -> dict:
        last = state["messages"][-1]
        results = []
        for call in last.tool_calls:
            tool = tools_by_name.get(call["name"])
            if tool is None:
                output = f"Error: unknown tool {call['name']}"
            else:
                try:
                    output = tool.invoke(call["args"])
                except Exception as exc:  # noqa: BLE001 - a crashing tool must not crash the agent
                    output = f"Error: {exc}"
                    # the agent sees the error, so must the operator: a tool that fails quietly
                    # (no permission, no network) otherwise only shows up as a weaker answer
                    log.warning("tool %s failed: %s: %s", call["name"], type(exc).__name__,
                                str(exc)[:300])  # fmt: skip
            results.append(ToolMessage(content=str(output), tool_call_id=call["id"]))
        return {"messages": results}

    def should_continue(state: AgentState) -> Literal["run_tools", "__end__"]:
        if state["steps"] >= max_steps:
            return END
        if getattr(state["messages"][-1], "tool_calls", None):
            return "run_tools"
        return END

    graph = StateGraph(AgentState)
    graph.add_node("call_model", call_model)
    graph.add_node("run_tools", run_tools)
    graph.add_edge(START, "call_model")
    graph.add_conditional_edges("call_model", should_continue)
    graph.add_edge("run_tools", "call_model")
    return graph.compile(checkpointer=checkpointer)
