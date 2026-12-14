"""R2d: OpsPilot's watch loop. Each cycle: detect -> triage -> group -> track (dedup) -> alert,
and with --investigate an LLM investigation for each NEW incident (never twice for the same one).

Usage:
    python scripts/watch.py --once                  one cycle, then stop
    python scripts/watch.py                         a cycle every 5 minutes until Ctrl+C
    options: --every SECONDS (300)  --window MINUTES (15)  --no-db (incidents kept in memory)
             --investigate [--critic]   investigate new incidents (LLM, costs tokens); it pauses
             at human approval: python scripts/approve.py <incident id> approve --by NAME
The window is longer than the cycle on purpose: rows reach App Insights late, so every minute is
looked at more than once. Dedup makes that safe.
"""

import argparse
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from app.adapters.executor.local import LocalPlatform
from app.adapters.telemetry.appinsights import build_appinsights_telemetry
from app.adapters.telemetry.appinsights_problems import build_problem_source
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.core.config import get_settings
from app.domain.problems import Decision
from app.evals.scoring import score_answer
from app.persistence.checkpointer import open_checkpointer
from app.persistence.incidents import open_incident_store
from app.services.alerts import build_alert
from app.services.incidents import QUIET, group_incidents, track
from app.services.investigation import build_investigation
from app.services.triage import triage

parser = argparse.ArgumentParser()
parser.add_argument("--once", action="store_true")
parser.add_argument("--every", type=int, default=300, help="seconds between cycles")
parser.add_argument("--window", type=int, default=15, help="minutes looked at in each cycle")
parser.add_argument("--investigate", action="store_true")
parser.add_argument("--critic", action="store_true")
parser.add_argument("--no-db", action="store_true")
args = parser.parse_args()

settings = get_settings()
source = build_problem_source(settings)
use_db = settings.database_url and not args.no_db
db_url = settings.database_url.get_secret_value() if use_db else None
SCENARIOS = Path("data/scenarios")


def running_scenario() -> str | None:
    return LocalPlatform().load().get("scenario")


def deploys_file() -> Path:
    """No real deploy history until R4: the running scenario's file, else the shared one."""
    name = running_scenario()
    if name and (SCENARIOS / name / "deploys.jsonl").exists():
        return SCENARIOS / name / "deploys.jsonl"
    return Path("data/deploys.jsonl")


def investigate(record, alert: dict, checkpointer) -> None:
    from app.adapters.llm.factory import build_chat_model
    from app.adapters.runbooks.factory import build_runbook_search

    start, end = record.first_seen - timedelta(minutes=10), datetime.now(UTC)
    telemetry = build_appinsights_telemetry(settings, deploys_file(), start, end)
    graph = build_investigation(
        build_chat_model(settings),
        telemetry,
        build_runbook_search(settings),
        KNOWN_SERVICES,
        critic=args.critic,
        checkpointer=checkpointer,
    )
    config = {"configurable": {"thread_id": record.id}}  # the incident id IS the thread id
    result = graph.invoke({"alert": json.dumps(alert, indent=2), "findings": []}, config)
    action = result["report"]["action"]
    target = f" to {action['to_version']}" if action["to_version"] else ""
    print(f"    ROOT CAUSE {result['report']['root_cause_service']}")
    print(f"    ACTION     {action['type']} {action['service']}{target}: {action['reason']}")
    print(
        f"    GATE       {result['decision']['status']} {'; '.join(result['decision']['reasons'])}"
    )
    if "__interrupt__" in result:
        print(f"    WAITING FOR APPROVAL: python scripts/approve.py {record.id} approve --by NAME")
    name = running_scenario()  # a known fake scenario is running: we can grade the answer
    if name and (SCENARIOS / name / "answer.json").exists():
        key = json.loads((SCENARIOS / name / "answer.json").read_text(encoding="utf-8"))
        score = score_answer(result["answer"], key, result["report"])
        print(f"    SCORE      {json.dumps(score)}  (answer key of running scenario {name})")


def cycle(store, checkpointer) -> None:
    now = datetime.now(UTC)
    triaged = triage(source.find_problems(now - timedelta(minutes=args.window), now))
    calls = source.find_calls(now - timedelta(days=1), now)  # a day: the map outlives outages
    tracked = track(store, group_incidents(triaged, calls), now)
    pages = sum(t.decision == Decision.PAGE for t in triaged)
    print(
        f"\n[{now:%H:%M:%S}] problems {len(triaged)} (page {pages}, watch {len(triaged) - pages})"
        f" | incidents: new {len(tracked.new)}, still open {len(tracked.updated)},"
        f" resolved {len(tracked.resolved)}"
    )
    for record in tracked.new:
        print(f"  NEW {record.id} [{', '.join(record.services)}]")
        alert = build_alert(record, calls, KNOWN_SERVICES)
        if alert is None:
            print("    no known service to investigate: a human has to look")
            continue
        print("    ALERT " + json.dumps(alert, indent=2).replace("\n", "\n    "))
        if args.investigate:
            # recorded BEFORE starting: even if this run crashes, it is never started twice
            store.save(record.model_copy(update={"thread_id": record.id}))
            investigate(record, alert, checkpointer)
    for record in tracked.updated:
        started = f", investigation {record.thread_id}" if record.thread_id else ""
        print(
            f"  open {record.id} [{', '.join(record.services)}]"
            f" last failure {record.last_seen:%H:%M:%S}{started}"
        )
    for record in tracked.resolved:
        print(f"  RESOLVED {record.id}: no failure for {QUIET.seconds // 60} minutes")


with open_incident_store(db_url) as store, open_checkpointer(db_url) as checkpointer:
    if checkpointer is None:
        checkpointer = InMemorySaver()  # approvals then only work inside this process
    print(
        f"watching App Insights: window {args.window} min, every {args.every} s,"
        f" incidents in {type(store).__name__}, investigate={args.investigate}"
    )
    try:
        while True:
            try:
                cycle(store, checkpointer)
            # on purpose: one bad cycle (network, KQL, LLM) must not kill the watcher
            except Exception as exc:  # noqa: BLE001
                print(f"  cycle failed, retrying next cycle: {type(exc).__name__}: {exc}")
            if args.once:
                break
            time.sleep(args.every)
    except KeyboardInterrupt:
        print("stopped")
