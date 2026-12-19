"""R6e: the code-fix graph. A thread of its own per incident (`<incident id>-fix`), so the ops
path (rollback at 3 AM) never waits for it:

    START -> reproduce -> fix -> human_approval (interrupt) -> open_pr -> END
                 |          |            |
                 +-> END    +-> END      +-> END  (no accepted test / no passing fix / rejected)

Like the investigation graph: no side effect before interrupt() (the node reruns on resume),
and the only write (open_pr) runs after an explicit, named accept.
"""

from collections.abc import Callable
from typing import NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agents.approval import Approval, parse_approval
from app.agents.fixer import FixResult
from app.agents.reproduce import ReproResult

# what an approver may answer to a code fix; review_accept = open it as a DRAFT pull request
FIX_DECISIONS = ("review_accept", "accept", "reject")


class FixState(TypedDict):
    incident_id: str
    report: dict
    repro: NotRequired[dict]  # ReproResult
    fix: NotRequired[dict]  # FixResult
    approval: NotRequired[Approval]
    pull_request: NotRequired[dict]


def fix_request(state: FixState) -> dict:
    """What the approver sees while the graph waits: the diff, the tests, the explanation."""
    fix, repro = state["fix"], state["repro"]
    return {
        "kind": "code_fix",
        "question": "Open a pull request with this fix? It is never merged by OpsPilot.",
        "service": fix["service"],
        "version": fix["version"],
        "explanation": fix["explanation"],
        "diff": fix["diff"],
        "test": repro["test"],
        "tests_passed": fix["run"]["passed"] if fix.get("run") else 0,
        "regression": repro["regression"],
        "previous": repro["previous"],
    }


def build_fix_graph(
    reproduce: Callable[[dict], ReproResult],
    fix: Callable[[dict, ReproResult], FixResult],
    open_pr: Callable[[FixState], dict] | None,
    checkpointer,
):
    if checkpointer is None:
        raise ValueError("the fix graph pauses for a human: it needs a checkpointer")

    def reproduce_node(state: FixState) -> dict:
        return {"repro": reproduce(state["report"]).model_dump(mode="json")}

    def fix_node(state: FixState) -> dict:
        return {"fix": fix(state["report"], ReproResult(**state["repro"])).model_dump(mode="json")}

    def approval_node(state: FixState) -> dict:
        answer = interrupt(fix_request(state))  # no side effects before this line
        approval = parse_approval(answer)
        decision = answer.get("decision") if isinstance(answer, dict) else None
        if decision not in FIX_DECISIONS or (decision == "reject") == approval["approved"]:
            approval["approved"] = False  # a contradictory or unknown answer is a no
        approval["decision"] = decision if decision in FIX_DECISIONS else "reject"
        return {"approval": approval}

    def open_pr_node(state: FixState) -> dict:
        return {"pull_request": open_pr(state)}

    graph = StateGraph(FixState)
    graph.add_node("reproduce", reproduce_node)
    graph.add_node("fix", fix_node)
    graph.add_node("human_approval", approval_node)
    graph.add_edge(START, "reproduce")
    graph.add_conditional_edges(
        "reproduce", lambda s: "fix" if s["repro"]["accepted"] else END, ["fix", END]
    )
    graph.add_conditional_edges(
        "fix", lambda s: "human_approval" if s["fix"]["accepted"] else END, ["human_approval", END]
    )
    if open_pr:
        graph.add_node("open_pr", open_pr_node)
        graph.add_conditional_edges(
            "human_approval",
            lambda s: "open_pr" if s["approval"]["approved"] else END,
            ["open_pr", END],
        )
        graph.add_edge("open_pr", END)
    else:
        graph.add_edge("human_approval", END)
    return graph.compile(checkpointer=checkpointer)
