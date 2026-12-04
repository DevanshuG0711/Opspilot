import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.llm.factory import build_chat_model
from app.adapters.telemetry.local import LocalTelemetry
from app.agents.prompts import INVESTIGATOR_PROMPT
from app.agents.tool_agent import build_agent
from app.core.config import get_settings
from app.evals.scoring import MAX_SCORE, score_answer
from app.tools.telemetry_tools import make_telemetry_tools

SCENARIOS = Path("data/scenarios")
RUNS_PER_SCENARIO = 3
MAX_STEPS = 10


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def dumb_baseline(folder: Path, alert: dict) -> tuple[str, int]:
    """The laziest possible 'agent': blame whatever service the alert names."""
    service = alert["service"]
    return f"Root-cause service: {service}. Proposed action: restart {service}.", 0


def make_agent_runner(settings):
    model = build_chat_model(settings)

    def run(folder: Path, alert: dict) -> tuple[str, int]:
        tools = make_telemetry_tools(LocalTelemetry(folder))
        agent = build_agent(model, tools, max_steps=MAX_STEPS)
        result = agent.invoke(
            {
                "messages": [
                    ("system", INVESTIGATOR_PROMPT),
                    ("human", f"Alert:\n{json.dumps(alert)}"),
                ],
                "steps": 0,
            }
        )
        return str(result["messages"][-1].content), result["steps"]

    return run


def row_text(r: dict) -> str:
    head = f"{r['scenario']:18} {r['run']:>3} {r['steps']:>5} {r['score']:>5}"
    tail = f"{r['service_ok']!s:7} {r['evidence']:>8} {r['action_ok']!s:6}"
    return f"{head}  {tail} {r['mentioned_red_herring']}"


settings = get_settings()
mode = sys.argv[1] if len(sys.argv) > 1 else "baseline"
run = make_agent_runner(settings) if mode == "agent" else dumb_baseline
runs = RUNS_PER_SCENARIO if mode == "agent" else 1

rows = []
for folder in sorted(p for p in SCENARIOS.iterdir() if p.is_dir()):
    alert = read_json(folder / "alert.json")
    answer = read_json(folder / "answer.json")
    for i in range(runs):
        base = {"scenario": folder.name, "run": i + 1}
        try:
            text, steps = run(folder, alert)
        except Exception as exc:  # noqa: BLE001 - one failed run must not stop the benchmark
            rows.append({**base, "failed": True, "error": str(exc)[:300]})
            continue
        scored_row = score_answer(text, answer)
        rows.append({**base, "failed": False, "steps": steps, "answer_text": text, **scored_row})

print("scenario            run steps score  service evidence action herring")
for r in rows:
    if r["failed"]:
        print(f"{r['scenario']:18} {r['run']:>3}  FAILED (not scored): {r['error'][:50]}")
    else:
        print(row_text(r))

scored = [r for r in rows if not r["failed"]]
failed = len(rows) - len(scored)
average = sum(r["score"] for r in scored) / len(scored) if scored else 0.0
print(f"\nmode={mode} average score: {average:.1f} / {MAX_SCORE:.0f}")
print(f"runs scored: {len(scored)}, runs failed: {failed}")

out = Path("benchmarks")
out.mkdir(exist_ok=True)
stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
path = out / f"{mode}-{stamp}.json"
report = {
    "mode": mode,
    "provider": settings.llm_provider,
    "average": round(average, 2),
    "runs_failed": failed,
    "rows": rows,
}
path.write_text(json.dumps(report, indent=2), encoding="utf-8")
print("saved:", path)
print("scenario            run steps score  service evidence action herring")
for r in rows:
    print(row_text(r))
average = sum(r["score"] for r in rows) / len(rows)
print(f"\nmode={mode} average score: {average:.1f} / {MAX_SCORE:.0f}")

out = Path("benchmarks")
out.mkdir(exist_ok=True)
stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
path = out / f"{mode}-{stamp}.json"
report = {
    "mode": mode,
    "provider": settings.llm_provider,
    "average": round(average, 2),
    "rows": rows,
}
path.write_text(json.dumps(report, indent=2), encoding="utf-8")
print("saved:", path)
