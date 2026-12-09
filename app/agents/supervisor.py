"""Supervisor graph: parallel specialists -> synthesize -> (optional) critic loop -> finalize.

START --Send x3--> specialist ---> synthesize ---> critic --approved / round cap--> finalize
                       ^               ^             |                                  |
                       |               +--feedback---+                             safety_gate
                       +--Send(follow-up question)---+                                  |
                                                                                       END
finalize (optional) turns the last answer into a structured report (app/domain/actions.py).
safety_gate (optional, needs finalize) checks the report's action with plain-code rules.
"""

import operator
from collections.abc import Callable
from typing import Annotated, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.agents.safety_gate import Gate, GateDecision

SPECIALISTS = ("logs", "metrics", "deploys")
MAX_CRITIC_ROUNDS = 2  # the critic reviews at most this many drafts


class Finding(TypedDict):
    specialist: str
    summary: str
    question: NotRequired[str]  # set when the finding answers a critic follow-up


class FollowUp(TypedDict):
    specialist: str
    question: str


class Verdict(TypedDict):
    approved: bool
    feedback: str  # what the synthesizer must fix in the next draft
    follow_ups: list[FollowUp]  # extra evidence to collect before redrafting


class InvestigationState(TypedDict):
    alert: str
    # operator.add = parallel specialists' lists are joined, not overwritten
    findings: Annotated[list[Finding], operator.add]
    answer: NotRequired[str]
    verdict: NotRequired[Verdict]
    rounds: NotRequired[int]  # how many drafts the critic has reviewed
    report: NotRequired[dict]  # IncidentReport as a plain dict, set by finalize
    decision: NotRequired[GateDecision]  # set by safety_gate: no_action | needs_approval | blocked


class SpecialistInput(TypedDict):
    """What one Send hands to one specialist run (its private input, not the shared state)."""

    specialist: str
    alert: str
    question: str  # "" on the first pass


# Injected behaviour: tests pass fakes, scripts pass LLM-backed functions.
RunSpecialist = Callable[[str, str, str], str]  # (name, alert, question) -> summary
Synthesize = Callable[[str, list[Finding], str], str]  # (alert, findings, feedback) -> answer
Critique = Callable[[str, list[Finding], str], Verdict]  # (alert, findings, answer) -> verdict
Finalize = Callable[[str], dict]  # (answer) -> IncidentReport as a dict


def build_supervisor(
    run_specialist: RunSpecialist,
    synthesize: Synthesize,
    critique: Critique | None = None,
    max_rounds: int = MAX_CRITIC_ROUNDS,
    checkpointer=None,
    finalize: Finalize | None = None,
    gate: Gate | None = None,
):
    if gate and not finalize:
        raise ValueError("the safety gate checks the structured report: pass finalize too")
    done = "finalize" if finalize else END  # where the graph goes once the answer is final

    def send(specialist: str, alert: str, question: str = "") -> Send:
        return Send("specialist", {"specialist": specialist, "alert": alert, "question": question})

    def dispatch(state: InvestigationState) -> list[Send]:
        return [send(s, state["alert"]) for s in SPECIALISTS]

    def specialist(task: SpecialistInput) -> dict:
        summary = run_specialist(task["specialist"], task["alert"], task["question"])
        finding: Finding = {"specialist": task["specialist"], "summary": summary}
        if task["question"]:
            finding["question"] = task["question"]
        return {"findings": [finding]}

    def synthesize_node(state: InvestigationState) -> dict:
        verdict = state.get("verdict")
        feedback = verdict["feedback"] if verdict and not verdict["approved"] else ""
        return {"answer": synthesize(state["alert"], state["findings"], feedback)}

    def critic_node(state: InvestigationState) -> dict:
        verdict = critique(state["alert"], state["findings"], state["answer"])
        return {"verdict": verdict, "rounds": state.get("rounds", 0) + 1}

    def finalize_node(state: InvestigationState) -> dict:
        return {"report": finalize(state["answer"])}

    def gate_node(state: InvestigationState) -> dict:
        return {"decision": gate(state["report"])}

    def after_critic(state: InvestigationState):
        verdict = state["verdict"]
        if verdict["approved"] or state["rounds"] >= max_rounds:
            return done
        follow_ups = [f for f in verdict["follow_ups"] if f["specialist"] in SPECIALISTS]
        if follow_ups:
            return [send(f["specialist"], state["alert"], f["question"]) for f in follow_ups]
        return "synthesize"  # no new evidence needed: just redraft with the feedback

    graph = StateGraph(InvestigationState)
    graph.add_node("specialist", specialist)
    graph.add_node("synthesize", synthesize_node)
    graph.add_conditional_edges(START, dispatch, ["specialist"])
    graph.add_edge("specialist", "synthesize")  # waits for all parallel runs to finish
    if finalize:
        graph.add_node("finalize", finalize_node)
        if gate:
            graph.add_node("safety_gate", gate_node)
            graph.add_edge("finalize", "safety_gate")
            graph.add_edge("safety_gate", END)
        else:
            graph.add_edge("finalize", END)
    if critique is None:
        graph.add_edge("synthesize", done)
    else:
        graph.add_node("critic", critic_node)
        graph.add_edge("synthesize", "critic")
        graph.add_conditional_edges("critic", after_critic, ["specialist", "synthesize", done])
    return graph.compile(checkpointer=checkpointer)
