import threading

from app.agents.supervisor import SPECIALISTS, build_supervisor


def fake_specialist(name: str, alert: str) -> str:
    return f"{name} saw: {alert}"


def join_findings(alert: str, findings: list) -> str:
    return " | ".join(sorted(f["summary"] for f in findings))


def run(run_specialist, synthesize=join_findings):
    graph = build_supervisor(run_specialist, synthesize)
    return graph.invoke({"alert": "orders-api 504", "findings": []})


def test_every_specialist_reports_once():
    result = run(fake_specialist)
    assert sorted(f["specialist"] for f in result["findings"]) == sorted(SPECIALISTS)


def test_synthesizer_sees_all_findings():
    seen = {}

    def synthesize(alert, findings):
        seen["count"] = len(findings)
        return "done"

    result = run(fake_specialist, synthesize)
    assert seen["count"] == len(SPECIALISTS)
    assert result["answer"] == "done"


def test_specialists_run_in_parallel():
    # The barrier only opens when all 3 specialists are waiting at the same time.
    # If they ran one after another, the first would wait alone and time out.
    barrier = threading.Barrier(len(SPECIALISTS), timeout=5)

    def waiting_specialist(name, alert):
        barrier.wait()
        return f"{name} ok"

    result = run(waiting_specialist)
    assert len(result["findings"]) == len(SPECIALISTS)
