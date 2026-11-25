from collections.abc import Callable
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from app.domain.alerts import AlertCategory, AlertClassification

ClassifyFn = Callable[[str], AlertClassification]


class AlertState(TypedDict):
    alert: str
    category: str
    reason: str
    report: str


def check_database(state: AlertState) -> dict:
    return {"report": "Check DB connections and pool settings"}


def check_deployment(state: AlertState) -> dict:
    return {"report": "Check recent deploys and consider a rollback"}


def escalate(state: AlertState) -> dict:
    return {"report": "Not sure what this is, call a human"}


def choose_next(state: AlertState) -> Literal["check_database", "check_deployment", "escalate"]:
    if state["category"] == AlertCategory.DATABASE:
        return "check_database"
    if state["category"] == AlertCategory.DEPLOYMENT:
        return "check_deployment"
    return "escalate"


def build_graph(classify_alert: ClassifyFn):
    def classify(state: AlertState) -> dict:
        result = classify_alert(state["alert"])
        return {"category": result.category.value, "reason": result.reason}

    graph = StateGraph(AlertState)
    graph.add_node("classify", classify)
    graph.add_node("check_database", check_database)
    graph.add_node("check_deployment", check_deployment)
    graph.add_node("escalate", escalate)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", choose_next)
    graph.add_edge("check_database", END)
    graph.add_edge("check_deployment", END)
    graph.add_edge("escalate", END)
    return graph.compile()
