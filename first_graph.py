from typing import TypedDict
from langgraph.graph import StateGraph, START, END


class State(TypedDict):
    alert: str
    category: str
    report: str


def classify(state: State):
    print("1) classify is running")
    if "db" in state["alert"].lower():
        return {"category": "database"}
    return {"category": "other"}


def check_database(state: State):
    print("2) check_database is running")
    return {"report": "DB connection pool is full"}


def escalate(state: State):
    print("2) escalate is running")
    return {"report": "Not sure what this is, call a human"}


def choose_next(state: State):
    if state["category"] == "database":
        return "check_database"
    return "escalate"


graph = StateGraph(State)
graph.add_node("classify", classify)
graph.add_node("check_database", check_database)
graph.add_node("escalate", escalate)

graph.add_edge(START, "classify")
graph.add_conditional_edges("classify", choose_next)
graph.add_edge("check_database", END)
graph.add_edge("escalate", END)

app = graph.compile()

result = app.invoke({"alert": "DB is very slow"})
print(result)