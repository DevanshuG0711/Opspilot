import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.llm.factory import build_chat_model
from app.adapters.runbooks.factory import build_runbook_search
from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.agents.code_specialist import make_code_investigator
from app.agents.critic import make_critic
from app.agents.prompts import INVESTIGATOR_PROMPT
from app.agents.reporter import make_reporter
from app.agents.safety_gate import make_gate
from app.agents.specialists import make_specialist_runner
from app.agents.supervisor import build_supervisor
from app.agents.synthesizer import make_synthesizer
from app.agents.tool_agent import build_agent
from app.core.config import get_settings
from app.evals.scoring import MAX_SCORE, score_answer, score_code, summarize_code
from app.tools.runbook_tools import make_runbook_tools
from app.tools.telemetry_tools import make_telemetry_tools

# --live: benchmark the App Insights snapshots (scripts/record_live.py) instead of local files
LIVE = "--live" in sys.argv
SCENARIOS = Path("data/live_scenarios" if LIVE else "data/scenarios")
CODE_ROOT = Path("data/customer_code")  # --code: the customer's source, one folder per version
RUNS_PER_SCENARIO = 3
MAX_STEPS = 10
PAUSE_SECONDS = 5  # breathing room between runs so the per-minute LLM limit can refill


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def dumb_baseline(folder: Path, alert: dict) -> tuple[str, int, None]:
    """The laziest possible 'agent': blame whatever service the alert names."""
    service = alert["service"]
    return f"Root-cause service: {service}. Proposed action: restart {service}.", 0, None


def make_agent_runner(settings):
    model = build_chat_model(settings)
    runbooks = build_runbook_search(settings)  # built once, shared by every run
    runbook_tools = make_runbook_tools(runbooks)

    def run(folder: Path, alert: dict) -> tuple[str, int, None]:
        tools = make_telemetry_tools(LocalTelemetry(folder)) + runbook_tools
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
        return str(result["messages"][-1].text), result["steps"], None  # no structured report

    return run, type(runbooks).__name__


def make_multi_runner(settings, with_critic: bool = False, with_code: bool = False):
    """Supervisor + 3 parallel specialists + synthesizer (Step 3), optionally + critic (Step 4),
    optionally + the code specialist (R5, --code)."""
    model = build_chat_model(settings)
    code = LocalCodeSnapshots(CODE_ROOT, KNOWN_SERVICES) if with_code else None
    runbooks = build_runbook_search(settings)
    synthesize = make_synthesizer(model, make_runbook_tools(runbooks))
    critique = make_critic(model) if with_critic else None
    finalize = make_reporter(model)

    def run(folder: Path, alert: dict) -> tuple[str, str, dict]:
        tools = make_telemetry_tools(LocalTelemetry(folder))
        specialists = make_specialist_runner(model, tools, sorted(KNOWN_SERVICES))
        gate = make_gate(KNOWN_SERVICES, LocalTelemetry(folder))
        investigate_code = (
            make_code_investigator(model, code, LocalTelemetry(folder), sorted(KNOWN_SERVICES))
            if code
            else None
        )
        graph = build_supervisor(
            specialists,
            synthesize,
            critique,
            finalize=finalize,
            gate=gate,
            investigate_code=investigate_code,
        )
        result = graph.invoke({"alert": json.dumps(alert), "findings": []})
        report = {**result["report"], "gate": result["decision"]}  # saved together in the row
        if "verdict" not in result:
            return result["answer"], "-", report  # steps spread over 4 agents
        # steps column shows critic rounds + whether the last draft was approved, e.g. r2ok
        approved = "ok" if result["verdict"]["approved"] else "no"
        return result["answer"], f"r{result['rounds']}{approved}", report

    return run, type(runbooks).__name__


def row_text(r: dict) -> str:
    head = f"{r['scenario']:18} {r['run']:>3} {r['steps']:>5} {r['score']:>5}"
    tail = f"{r['service_ok']!s:7} {r['evidence']:>8} {r['action_ok']!s:6}"
    report = r.get("report") or {}
    proposed = report["action"]["type"] if report else "-"
    gate = report.get("gate", {}).get("status", "-")
    code = r.get("code")  # R5: class / change-code / location, when the report has them
    marks = (
        ""
        if not code
        else " "
        + "".join(
            "-" if code[k] is None else "y" if code[k] else "n"
            for k in ("class_ok", "change_ok", "location_ok")
        )
        + f" {code['cause_class']}"
    )
    return f"{head}  {tail} {r['mentioned_red_herring']!s:7} {proposed:20} {gate}{marks}"


mode = sys.argv[1] if len(sys.argv) > 1 else "baseline"
if mode == "fix":  # R6g: the code-fix track has its own runner and grades
    import runpy

    runpy.run_path(str(Path(__file__).with_name("run_fix_benchmark.py")), run_name="__main__")
    sys.exit(0)
settings = get_settings()
# optional: run only these scenarios, e.g. `critic memory_leak`
only = {a for a in sys.argv[2:] if not a.startswith("--")}
if mode == "agent":
    run, runbooks_used = make_agent_runner(settings)
    runs = RUNS_PER_SCENARIO
elif mode in ("multi", "critic"):
    run, runbooks_used = make_multi_runner(
        settings, with_critic=mode == "critic", with_code="--code" in sys.argv
    )
    runs = RUNS_PER_SCENARIO
else:
    run, runbooks_used = dumb_baseline, None
    runs = 1
print("runbooks:", runbooks_used)

rows = []
folders = sorted(p for p in SCENARIOS.iterdir() if p.is_dir() and (not only or p.name in only))
if only and len(folders) != len(only):
    sys.exit(
        f"unknown scenario in {sorted(only)}; known: {sorted(p.name for p in SCENARIOS.iterdir())}"
    )
for folder in folders:
    alert = read_json(folder / "alert.json")
    answer = read_json(folder / "answer.json")
    for i in range(runs):
        base = {"scenario": folder.name, "run": i + 1}
        if rows and mode != "baseline":
            time.sleep(PAUSE_SECONDS)
        try:
            text, steps, report = run(folder, alert)
        except Exception as exc:  # noqa: BLE001 - one failed run must not stop the benchmark
            rows.append({**base, "failed": True, "error": str(exc)[:300]})
            print(f"  {folder.name} run {i + 1}: FAILED", flush=True)
            continue
        scored_row = score_answer(text, answer, report) | {"code": score_code(report, answer)}
        rows.append(
            {**base, "failed": False, "steps": steps, "answer_text": text, "report": report}
            | scored_row
        )
        print(f"  {folder.name} run {i + 1}: score {scored_row['score']}", flush=True)

print(
    "scenario            run steps score  service evidence action herring proposed  gate  code(class,change,line)"
)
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
code_summary = summarize_code([r["code"] for r in scored])
if code_summary["runs"]:  # class / change / location: right out of applicable runs
    print("code (class / change / location):", code_summary)

out = Path("benchmarks")
out.mkdir(exist_ok=True)
stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
path = (
    out / f"{mode}{'-code' if '--code' in sys.argv else ''}{'-live' if LIVE else ''}-{stamp}.json"
)
report = {
    "mode": mode,
    "data": "App Insights snapshots" if LIVE else "local files",
    "provider": settings.llm_provider,
    "runbooks": runbooks_used,
    "average": round(average, 2),
    "code": code_summary,
    "runs_failed": failed,
    "rows": rows,
}
path.write_text(json.dumps(report, indent=2), encoding="utf-8")
print("saved:", path)
