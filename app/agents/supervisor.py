"""Supervisor graph: parallel specialists -> synthesize -> (optional) critic loop -> finalize.

START --Send x3--> specialist ---> synthesize ---> critic --approved / round cap--> finalize
                       ^               ^             |                                  |
                       |               +--feedback---+                             safety_gate
                       +--Send(follow-up question)---+                                  |
                                                       END <--no_action / blocked--+
                                                        ^                         needs_approval
                                                        +------- human_approval <-----+
                                                        +-- execute_action <- approved
code (optional, R5) sits between specialist and synthesize: once the 3 specialists are done it
reads the running source code, starting from their findings (error text -> code line). It runs
once per investigation; on a critic follow-up round it is a no-op.
finalize (optional) turns the last answer into a structured report (app/domain/actions.py).
safety_gate (optional, needs finalize) checks the report's action with plain-code rules.
human_approval (optional, needs the gate and a checkpointer) pauses the graph with interrupt()
until a person resumes it with Command(resume={"approved": ..., "by": ...}).
execute_action (optional, needs human_approval) runs only after an explicit, signed yes.
"""

import operator
from collections.abc import Callable
from typing import Annotated, NotRequired, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from app.agents.approval import Approval, approval_request, parse_approval
from app.agents.execution import Execution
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
    approval: NotRequired[Approval]  # set by human_approval when a person answers
    execution: NotRequired[Execution]  # set by execute_action: what was done, did it help


class SpecialistInput(TypedDict):
    """What one Send hands to one specialist run (its private input, not the shared state)."""

    specialist: str
    alert: str
    question: str  # "" on the first pass


# Injected behaviour: tests pass fakes, scripts pass LLM-backed functions.
RunSpecialist = Callable[[str, str, str], str]  # (name, alert, question) -> summary
Synthesize = Callable[[str, list[Finding], str], str]  # (alert, findings, feedback) -> answer
Critique = Callable[[str, list[Finding], str], Verdict]  # (alert, findings, answer) -> verdict
InvestigateCode = Callable[[str, list[Finding]], str]  # (alert, findings) -> code summary
Finalize = Callable[[str], dict]  # (answer) -> IncidentReport as a dict
Execute = Callable[[dict, str], Execution]  # (action, idempotency key) -> what happened


def build_supervisor(
    run_specialist: RunSpecialist,
    synthesize: Synthesize,
    critique: Critique | None = None,
    max_rounds: int = MAX_CRITIC_ROUNDS,
    checkpointer=None,
    finalize: Finalize | None = None,
    gate: Gate | None = None,
    human_approval: bool = False,
    execute: Execute | None = None,
    investigate_code: InvestigateCode | None = None,
):
    if gate and not finalize:
        raise ValueError("the safety gate checks the structured report: pass finalize too")
    if human_approval and not gate:
        raise ValueError("only actions that passed the safety gate go to a human: pass gate too")
    if execute and not human_approval:
        raise ValueError("nothing is executed without a human's approval: set human_approval")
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

    def code_node(state: InvestigationState) -> dict:
        if any(f["specialist"] == "code" for f in state["findings"]):
            return {}  # a critic follow-up round: the code was already read
        summary = investigate_code(state["alert"], state["findings"])
        return {"findings": [{"specialist": "code", "summary": summary}]}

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

    def after_gate(state: InvestigationState) -> str:
        return "human_approval" if state["decision"]["status"] == "needs_approval" else END

    def approval_node(state: InvestigationState) -> dict:
        # interrupt() saves the state and stops here. On resume this node runs again from the
        # top and interrupt() returns the human's answer. So no side effects before it.
        answer = interrupt(approval_request(state))
        return {"approval": parse_approval(answer)}

    def after_approval(state: InvestigationState) -> str:
        return "execute_action" if state["approval"]["approved"] else END

    def execute_node(state: InvestigationState, config: RunnableConfig) -> dict:
        if state.get("approval", {}).get("approved") is not True:  # belt and braces
            skipped = {"status": "skipped", "detail": "not approved", "verified": None}
            return {"execution": {**skipped, "verification": ""}}
        # One investigation = one thread = at most one execution of its action.
        key = config["configurable"]["thread_id"]
        return {"execution": execute(state["report"]["action"], key)}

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
    if investigate_code:  # waits for all parallel runs, then reads code from their findings
        graph.add_node("code", code_node)
        graph.add_edge("specialist", "code")
        graph.add_edge("code", "synthesize")
    else:
        graph.add_edge("specialist", "synthesize")  # waits for all parallel runs to finish
    if finalize:
        graph.add_node("finalize", finalize_node)
        if gate:
            graph.add_node("safety_gate", gate_node)
            graph.add_edge("finalize", "safety_gate")
            if human_approval:
                graph.add_node("human_approval", approval_node)
                graph.add_conditional_edges("safety_gate", after_gate, ["human_approval", END])
                if execute:
                    graph.add_node("execute_action", execute_node)
                    graph.add_conditional_edges(
                        "human_approval", after_approval, ["execute_action", END]
                    )
                    graph.add_edge("execute_action", END)
                else:
                    graph.add_edge("human_approval", END)
            else:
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
