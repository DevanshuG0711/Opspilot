import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agents.execution import make_execute
from app.agents.supervisor import build_supervisor

ACTION = {"type": "restart", "service": "payments-api", "to_version": None, "reason": "OOM"}
REPORT = {"root_cause_service": "payments-api", "evidence": ["out_of_memory"], "action": ACTION}


class FakeExecutor:
    def __init__(self, status="done", ok=True):
        self.status, self.ok = status, ok
        self.calls, self.verified = [], 0

    def execute(self, action, key):
        self.calls.append((action["type"], key))
        return {"status": self.status, "detail": "x"}

    def verify(self):
        self.verified += 1
        return {"ok": self.ok, "detail": "6 test orders"}


def build(executor, saver):
    return build_supervisor(
        lambda name, alert, question="": f"{name} ok",
        lambda alert, findings, feedback="": "restart payments-api",
        finalize=lambda answer: REPORT,
        gate=lambda report: {"status": "needs_approval", "reasons": []},
        human_approval=True,
        execute=make_execute(executor),
        checkpointer=saver,
    )


def run_and_answer(executor, answer, thread="inc-1"):
    graph = build(executor, InMemorySaver())
    config = {"configurable": {"thread_id": thread}}
    graph.invoke({"alert": "payments-api 503", "findings": []}, config)
    return graph.invoke(Command(resume=answer), config)


def test_approved_action_is_executed_once_with_the_thread_as_key_then_verified():
    executor = FakeExecutor()
    result = run_and_answer(executor, {"approved": True, "by": "devanshu"})
    assert executor.calls == [("restart", "inc-1")]
    assert executor.verified == 1
    assert result["execution"]["verified"] is True


def test_rejected_action_is_never_executed():
    executor = FakeExecutor()
    result = run_and_answer(executor, {"approved": False, "by": "devanshu"})
    assert executor.calls == []
    assert "execution" not in result


def test_unsigned_yes_is_never_executed():
    executor = FakeExecutor()
    run_and_answer(executor, {"approved": True})  # no name: parse_approval turns it into a no
    assert executor.calls == []


def test_an_action_that_did_not_help_is_reported_as_not_verified():
    result = run_and_answer(FakeExecutor(ok=False), {"approved": True, "by": "devanshu"})
    assert result["execution"]["status"] == "done"
    assert result["execution"]["verified"] is False


def test_nothing_done_means_nothing_to_verify():
    for status in ("failed", "already_attempted"):
        executor = FakeExecutor(status=status)
        result = make_execute(executor)(ACTION, "k")
        assert executor.verified == 0
        assert result["verified"] is None


def test_executing_needs_human_approval_in_the_graph():
    with pytest.raises(ValueError, match="approval"):
        build_supervisor(
            lambda *a: "",
            lambda *a: "",
            finalize=lambda a: REPORT,
            gate=lambda r: {"status": "needs_approval", "reasons": []},
            execute=make_execute(FakeExecutor()),
        )
