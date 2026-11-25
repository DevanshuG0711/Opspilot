from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class AlertState(TypedDict):
    alert: str
    category: str
    report: str


def classify(state: AlertState) -> dict:
    if "db" in state["alert"].lower():
        return {"category": "database"}
    return {"category": "other"}


def check_database(state: AlertState) -> dict:
    return {"report": "DB connection pool is full"}


def escalate(state: AlertState) -> dict:
    return {"report": "Not sure what this is, call a human"}


def choose_next(state: AlertState) -> str:
    if state["category"] == "database":
        return "check_database"
    return "escalate"


def build_graph():
    graph = StateGraph(AlertState)
    graph.add_node("classify", classify)
    graph.add_node("check_database", check_database)
    graph.add_node("escalate", escalate)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges("classify", choose_next)
    graph.add_edge("check_database", END)
    graph.add_edge("escalate", END)
    return graph.compile()