"""Supervisor graph: fan out to specialists in parallel, then synthesize one answer.

START --Send x3--> specialist(logs) ┐
                   specialist(metrics) ├--> synthesize --> END
                   specialist(deploys) ┘
"""

import operator
from collections.abc import Callable
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

SPECIALISTS = ("logs", "metrics", "deploys")


class Finding(TypedDict):
    specialist: str
    summary: str


class InvestigationState(TypedDict):
    alert: str
    # operator.add = parallel specialists' lists are joined, not overwritten
    findings: Annotated[list[Finding], operator.add]
    answer: str


class SpecialistInput(TypedDict):
    """What one Send hands to one specialist run (its private input, not the shared state)."""

    specialist: str
    alert: str


# Injected behaviour: tests pass fakes, scripts pass LLM-backed functions (Step 3b/3c).
RunSpecialist = Callable[[str, str], str]  # (specialist name, alert) -> summary
Synthesize = Callable[[str, list[Finding]], str]  # (alert, findings) -> final answer


def build_supervisor(run_specialist: RunSpecialist, synthesize: Synthesize, checkpointer=None):
    def dispatch(state: InvestigationState) -> list[Send]:
        return [Send("specialist", {"specialist": s, "alert": state["alert"]}) for s in SPECIALISTS]

    def specialist(task: SpecialistInput) -> dict:
        summary = run_specialist(task["specialist"], task["alert"])
        return {"findings": [{"specialist": task["specialist"], "summary": summary}]}

    def synthesize_node(state: InvestigationState) -> dict:
        return {"answer": synthesize(state["alert"], state["findings"])}

    graph = StateGraph(InvestigationState)
    graph.add_node("specialist", specialist)
    graph.add_node("synthesize", synthesize_node)
    graph.add_conditional_edges(START, dispatch, ["specialist"])
    graph.add_edge("specialist", "synthesize")  # waits for all parallel runs to finish
    graph.add_edge("synthesize", END)
    return graph.compile(checkpointer=checkpointer)
