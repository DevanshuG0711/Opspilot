import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agents.approval import parse_approval
from app.agents.supervisor import build_supervisor

REPORT = {
    "root_cause_service": "payments-api",
    "evidence": ["out_of_memory"],
    "action": {"type": "restart", "service": "payments-api", "to_version": None, "reason": "OOM"},
}


class Calls:
    def __init__(self):
        self.specialists = 0

    def specialist(self, name, alert, question=""):
        self.specialists += 1
        return f"{name} ok"

    def synthesize(self, alert, findings, feedback=""):
        return "1) payments-api 2) out_of_memory 3) restart payments-api"


def build(status, saver, calls=None):
    calls = calls or Calls()
    return build_supervisor(
        calls.specialist,
        calls.synthesize,
        finalize=lambda answer: REPORT,
        gate=lambda report: {"status": status, "reasons": []},
        human_approval=True,
        checkpointer=saver,
    )


def start(graph, thread="t1"):
    config = {"configurable": {"thread_id": thread}}
    return graph.invoke({"alert": "payments-api 503", "findings": []}, config), config


def test_a_gated_action_pauses_and_shows_the_human_what_to_judge():
    saver = InMemorySaver()
    graph = build("needs_approval", saver)
    result, config = start(graph)

    request = result["__interrupt__"][0].value
    assert request["action"]["type"] == "restart"
    assert "out_of_memory" in request["answer"]
    assert "approval" not in result
    assert graph.get_state(config).next == ("human_approval",)  # paused, saved, waiting


def test_resume_with_a_named_yes_records_the_approval():
    saver = InMemorySaver()
    graph = build("needs_approval", saver)
    _, config = start(graph)

    result = graph.invoke(Command(resume={"approved": True, "by": "devanshu"}), config)

    assert result["approval"]["approved"] is True
    assert result["approval"]["by"] == "devanshu"
    assert graph.get_state(config).next == ()  # finished


def test_blocked_and_no_action_never_ask_a_human():
    for status in ("blocked", "no_action"):
        result, _ = start(build(status, InMemorySaver()))
        assert "__interrupt__" not in result
        assert "approval" not in result


def test_resume_later_from_a_new_graph_does_not_redo_the_investigation():
    # Like a different process the next morning: new graph object, same saved checkpoints.
    saver = InMemorySaver()
    first = Calls()
    _, config = start(build("needs_approval", saver, first))
    assert first.specialists == 3

    later = Calls()
    result = build("needs_approval", saver, later).invoke(
        Command(resume={"approved": False, "by": "oncall", "comment": "wait for traffic dip"}),
        config,
    )
    assert later.specialists == 0  # only the paused node ran again
    assert result["approval"]["approved"] is False
    assert result["approval"]["comment"] == "wait for traffic dip"


@pytest.mark.parametrize(
    "raw",
    [
        "yes",
        {"approved": "true", "by": "x"},  # a string, not True
        {"approved": 1, "by": "x"},
        {"approved": True},  # nobody named
        {"approved": True, "by": "   "},
        None,
    ],
)
def test_anything_but_an_explicit_named_yes_is_a_no(raw):
    assert parse_approval(raw)["approved"] is False


def test_human_approval_needs_the_safety_gate():
    with pytest.raises(ValueError, match="gate"):
        build_supervisor(
            Calls().specialist,
            Calls().synthesize,
            finalize=lambda a: REPORT,
            human_approval=True,
        )


def test_approve_script_style_resume_with_placeholder_functions():
    # scripts/approve.py rebuilds the graph with functions that must never run.
    saver = InMemorySaver()
    _, config = start(build("needs_approval", saver))

    def boom(*_):
        raise RuntimeError("must not run on resume")

    resumer = build_supervisor(
        boom, boom, critique=boom, finalize=boom, gate=boom, human_approval=True, checkpointer=saver
    )
    state = resumer.get_state(config)
    assert state.next == ("human_approval",)
    assert state.tasks[0].interrupts[0].value["action"]["type"] == "restart"

    result = resumer.invoke(Command(resume={"approved": True, "by": "devanshu"}), config)
    assert result["approval"]["approved"] is True
