import threading

import pytest

from app.agents.supervisor import MAX_CRITIC_ROUNDS, SPECIALISTS, build_supervisor


class Recorder:
    """Fake specialist + synthesizer that remember how they were called."""

    def __init__(self):
        self.specialist_calls = []  # (name, question)
        self.feedbacks = []  # feedback given to each synthesize call
        self.lock = threading.Lock()  # specialists run in parallel threads

    def specialist(self, name, alert, question=""):
        with self.lock:
            self.specialist_calls.append((name, question))
        return f"{name} answered: {question or alert}"

    def synthesize(self, alert, findings, feedback=""):
        self.feedbacks.append(feedback)
        return f"draft {len(self.feedbacks)} from {len(findings)} findings"


def verdict(approved, feedback="", follow_ups=()):
    return {"approved": approved, "feedback": feedback, "follow_ups": list(follow_ups)}


def scripted_critic(*verdicts):
    remaining = list(verdicts)
    return lambda alert, findings, answer: remaining.pop(0)


def run(rec, critique=None):
    graph = build_supervisor(rec.specialist, rec.synthesize, critique)
    return graph.invoke({"alert": "orders-api 504", "findings": []})


# --- Step 3 behaviour (no critic) ---


def test_every_specialist_reports_once():
    result = run(Recorder())
    assert sorted(f["specialist"] for f in result["findings"]) == sorted(SPECIALISTS)


def test_without_critic_the_first_draft_is_final():
    rec = Recorder()
    result = run(rec)
    assert result["answer"] == "draft 1 from 3 findings"
    assert "verdict" not in result


def test_specialists_run_in_parallel():
    # The barrier only opens when all 3 specialists are waiting at the same time.
    # If they ran one after another, the first would wait alone and time out.
    barrier = threading.Barrier(len(SPECIALISTS), timeout=5)

    def waiting_specialist(name, alert, question=""):
        barrier.wait()
        return f"{name} ok"

    graph = build_supervisor(waiting_specialist, Recorder().synthesize)
    result = graph.invoke({"alert": "x", "findings": []})
    assert len(result["findings"]) == len(SPECIALISTS)


# --- Step 4 critic loop ---


def test_critic_approves_first_draft():
    rec = Recorder()
    result = run(rec, scripted_critic(verdict(True)))
    assert result["rounds"] == 1
    assert result["verdict"]["approved"] is True
    assert len(rec.specialist_calls) == 3  # no extra work


def test_feedback_only_triggers_a_redraft_without_new_evidence():
    rec = Recorder()
    critic = scripted_critic(verdict(False, feedback="action too strong"), verdict(True))
    result = run(rec, critic)
    assert rec.feedbacks == ["", "action too strong"]
    assert len(rec.specialist_calls) == 3
    assert result["answer"] == "draft 2 from 3 findings"


def test_follow_up_reruns_only_that_specialist_with_the_question():
    rec = Recorder()
    ask = {"specialist": "metrics", "question": "is payments latency new?"}
    critic = scripted_critic(verdict(False, "check latency", [ask]), verdict(True))
    result = run(rec, critic)

    assert rec.specialist_calls[3:] == [("metrics", "is payments latency new?")]
    follow_up = result["findings"][-1]
    assert follow_up["question"] == "is payments latency new?"
    assert result["answer"] == "draft 2 from 4 findings"
    assert result["rounds"] == 2


def test_round_cap_stops_a_never_satisfied_critic():
    rec = Recorder()
    critic = scripted_critic(*[verdict(False, "still bad")] * 10)
    result = run(rec, critic)
    assert result["rounds"] == MAX_CRITIC_ROUNDS
    assert result["verdict"]["approved"] is False  # kept so a human can see it
    assert len(rec.feedbacks) == MAX_CRITIC_ROUNDS


def test_unknown_specialist_in_follow_up_is_ignored():
    rec = Recorder()
    bogus = {"specialist": "database", "question": "drop tables?"}
    critic = scripted_critic(verdict(False, "fix it", [bogus]), verdict(True))
    run(rec, critic)
    assert all(name in SPECIALISTS for name, _ in rec.specialist_calls)
    assert len(rec.specialist_calls) == 3  # went straight back to synthesize


# --- Week 3 Step 1: structured report ---


def fake_finalize(answer):
    return {"root_cause_service": "payments-api", "evidence": [], "action": {"type": answer}}


def test_finalize_turns_the_final_answer_into_a_report():
    graph = build_supervisor(Recorder().specialist, Recorder().synthesize, finalize=fake_finalize)
    result = graph.invoke({"alert": "x", "findings": []})
    assert result["report"]["action"]["type"] == "draft 1 from 3 findings"


def test_finalize_runs_once_on_the_last_draft_after_the_critic():
    rec, seen = Recorder(), []
    critic = scripted_critic(verdict(False, "fix"), verdict(True))
    graph = build_supervisor(
        rec.specialist, rec.synthesize, critic, finalize=lambda a: seen.append(a) or {}
    )
    graph.invoke({"alert": "x", "findings": []})
    assert seen == ["draft 2 from 3 findings"]  # not the rejected first draft


# --- Week 3 Step 2: safety gate ---


def test_safety_gate_checks_the_final_report():
    seen = []

    def gate(report):
        seen.append(report)
        return {"status": "blocked", "reasons": ["test"]}

    rec = Recorder()
    graph = build_supervisor(rec.specialist, rec.synthesize, finalize=fake_finalize, gate=gate)
    result = graph.invoke({"alert": "x", "findings": []})
    assert seen == [result["report"]]  # it saw exactly the final report
    assert result["decision"] == {"status": "blocked", "reasons": ["test"]}


def test_gate_without_a_report_is_a_wiring_error():
    with pytest.raises(ValueError, match="finalize"):
        build_supervisor(Recorder().specialist, Recorder().synthesize, gate=lambda r: {})


# --- R5 code specialist ---


def test_code_is_read_after_all_specialists_and_before_the_draft():
    rec, seen = Recorder(), []

    def investigate_code(alert, findings):
        seen.append(sorted(f["specialist"] for f in findings))
        return "config: payments-api app/config.py:6"

    graph = build_supervisor(rec.specialist, rec.synthesize, investigate_code=investigate_code)
    result = graph.invoke({"alert": "orders-api 502", "findings": []})
    assert seen == [sorted(SPECIALISTS)]  # it saw every specialist's findings
    assert result["findings"][-1] == {
        "specialist": "code",
        "summary": "config: payments-api app/config.py:6",
    }
    assert result["answer"] == "draft 1 from 4 findings"


def test_code_is_read_once_even_when_the_critic_asks_for_more():
    rec, calls = Recorder(), []
    critic = scripted_critic(
        verdict(False, "check logs", [{"specialist": "logs", "question": "which code?"}]),
        verdict(True),
    )
    graph = build_supervisor(
        rec.specialist, rec.synthesize, critic, investigate_code=lambda a, f: calls.append(1) or "c"
    )
    result = graph.invoke({"alert": "x", "findings": []})
    assert result["rounds"] == 2 and ("logs", "which code?") in rec.specialist_calls
    assert len(calls) == 1
    assert [f["specialist"] for f in result["findings"]].count("code") == 1
