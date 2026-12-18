"""R3: OpsPilot's worker. Takes jobs from the Postgres queue and carries them out:
    investigate  an incident (LLM; pauses at human approval)  -> then queues its email
    notify       email about an incident (Logic App, or logs/outbox.jsonl when none is set)
    resume       an approver's decision from the web page (the action runs only with --execute)

Usage:
    python scripts/worker.py [--once] [--execute] [--critic] [--code] [--every SECONDS]
    --once: run every job that is due, then stop.
    --code (R5e): the code specialist reads the running release's source: GitHub when
    CODE_REPO is set (tag <service>-<version>), else data/customer_code.
PLATFORM=containerapps (R4c): deploy history from Container Apps revisions, and --execute acts
there (rollback = an earlier revision's containers, restart = restart the live revision).
Otherwise the local platform and the running scenario's deploys file.
Several workers may run at once: each job is taken by exactly one (FOR UPDATE SKIP LOCKED).
A job that crashes is retried later; each handler checks first what was already done, so a
retry continues the work instead of doing it twice.
"""

import argparse
import json
import os
import socket
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from langgraph.types import Command

from app.adapters.code.factory import build_code_reader
from app.adapters.executor.local import LocalExecutor, LocalPlatform
from app.adapters.notify.logic_apps import build_notifier
from app.adapters.telemetry.appinsights import build_appinsights_telemetry
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.agents.execution import make_execute
from app.core.config import get_settings
from app.evals.scoring import score_answer
from app.persistence.investigations import read_investigation
from app.persistence.stores import open_stores
from app.services.investigation import build_investigation, build_resume_graph
from app.services.notifications import build_email
from app.worker.runner import run_one

parser = argparse.ArgumentParser()
parser.add_argument("--once", action="store_true")
parser.add_argument("--execute", action="store_true", help="carry out approved actions")
parser.add_argument("--critic", action="store_true")
parser.add_argument("--code", action="store_true", help="read the running source code (R5)")
parser.add_argument("--every", type=int, default=5, help="seconds to wait when the queue is empty")
args = parser.parse_args()

settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set: the job queue lives in Postgres")
BASE_URL = settings.public_base_url or "http://127.0.0.1:8000"
SCENARIOS = Path("data/scenarios")
WORKER = f"{socket.gethostname()}-{os.getpid()}"


def running_scenario() -> str | None:
    """Which fake scenario runs: set by scripts/stack.py in Docker, else the local platform."""
    return os.getenv("OPSPILOT_SCENARIO") or LocalPlatform().load().get("scenario")


def deploys_file() -> Path:
    """No real deploy history until R4: the running scenario's file, else the shared one."""
    name = running_scenario()
    if name and (SCENARIOS / name / "deploys.jsonl").exists():
        return SCENARIOS / name / "deploys.jsonl"
    return Path("data/deploys.jsonl")


def print_result(result: dict) -> None:
    report, decision = result["report"], result["decision"]
    action = report["action"]
    target = f" to {action['to_version']}" if action["to_version"] else ""
    print(f"    ROOT CAUSE {report['root_cause_service']}")
    print(f"    ACTION     {action['type']} {action['service']}{target}: {action['reason']}")
    print(f"    GATE       {decision['status']} {'; '.join(decision['reasons'])}")
    if report.get("cause_class") not in (None, "unknown"):
        change = "code must change" if report["change_code"] else "no code change"
        places = ", ".join(
            f"{c['service']} {c['file']}:{c['line']}" for c in report["code_locations"]
        )
        print(f"    CAUSE      {report['cause_class']}, {change}: {places or 'no locations'}")
    name = running_scenario()  # a known fake scenario is running: grade the answer
    if name and (SCENARIOS / name / "answer.json").exists():
        key = json.loads((SCENARIOS / name / "answer.json").read_text(encoding="utf-8"))
        score = score_answer(result["answer"], key, report)
        print(f"    SCORE      {json.dumps(score)}  (answer key of running scenario {name})")


def make_handlers(db, notifier):
    from app.adapters.llm.factory import build_chat_model
    from app.adapters.runbooks.factory import build_runbook_search

    model, runbooks = build_chat_model(settings), build_runbook_search(settings)
    azure = None
    if settings.platform == "containerapps":
        from app.adapters.executor.container_apps import ContainerAppsExecutor, build_container_apps

        azure = build_container_apps(settings)
    if not args.execute:
        executor = None
    elif azure:
        executor = ContainerAppsExecutor(azure, db.executions, KNOWN_SERVICES)
    else:
        executor = LocalExecutor(LocalPlatform.from_settings(settings))
    execute = make_execute(executor) if executor else None
    deploys = azure.deploys if azure else None  # None: the running scenario's file
    code = build_code_reader(settings, KNOWN_SERVICES) if args.code else None
    if args.code and code is None:
        sys.exit("--code needs CODE_REPO (GitHub) or the data/customer_code folder")

    def queue_email(incident_id: str) -> None:
        db.jobs.enqueue("notify", {"incident_id": incident_id}, dedup_key=f"notify:{incident_id}")

    def investigate(payload: dict) -> None:
        record = db.incidents.get(payload["incident_id"])
        config = {"configurable": {"thread_id": record.thread_id or record.id}}
        start, end = record.first_seen - timedelta(minutes=10), datetime.now(UTC)
        telemetry = build_appinsights_telemetry(settings, deploys or deploys_file(), start, end)
        graph = build_investigation(
            model,
            telemetry,
            runbooks,
            KNOWN_SERVICES,
            critic=args.critic,
            checkpointer=db.saver,
            code=code,
        )
        saved = graph.get_state(config)
        if saved.values and (not saved.next or any(t.interrupts for t in saved.tasks)):
            print(f"  {record.id}: already investigated, nothing to redo")
        elif saved.values:
            print(
                f"  {record.id}: an earlier attempt stopped midway: continuing from its checkpoint"
            )
            print_result(graph.invoke(None, config))
        else:
            print(f"  {record.id}: investigating")
            alert = json.dumps(payload["alert"], indent=2)
            print_result(graph.invoke({"alert": alert, "findings": []}, config))
        queue_email(record.id)  # one email per incident, whatever happened above

    def notify(payload: dict) -> None:
        record = db.incidents.get(payload["incident_id"])
        inv = read_investigation(db.saver, record.thread_id) if record.thread_id else None
        email = build_email(record, inv, BASE_URL, KNOWN_SERVICES)
        notifier.send(email)
        print(f"  {record.id}: email sent: {email['subject']}")

    def resume(payload: dict) -> None:
        config = {"configurable": {"thread_id": payload["thread_id"]}}
        graph = build_resume_graph(db.saver, execute)
        saved = graph.get_state(config)
        if saved.next == ("human_approval",):
            result = graph.invoke(Command(resume=payload["answer"]), config)
        elif saved.next and execute:
            # an earlier attempt crashed after the decision: finish it. The executor's ledger
            # makes sure the action itself still runs at most once.
            result = graph.invoke(None, config)
        else:
            print(f"  {payload['incident_id']}: nothing to resume (next: {saved.next})")
            return
        print(f"  {payload['incident_id']}: APPROVAL {json.dumps(result['approval'])}")
        if "execution" in result:
            print(f"  {payload['incident_id']}: EXECUTION {json.dumps(result['execution'])}")
        elif result["approval"]["approved"] and not execute:
            print("    approved, but this worker runs without --execute: nothing was changed")

    return {"investigate": investigate, "notify": notify, "resume": resume}, queue_email


with open_stores(settings.database_url.get_secret_value()) as db:
    handlers, queue_email = make_handlers(db, build_notifier(settings))

    def give_up(job, error: str) -> None:
        print(f"  job {job.id} ({job.kind}) failed for good: {error}")
        if job.kind == "investigate":  # a human must still hear about the incident
            queue_email(job.payload["incident_id"])

    print(
        f"worker {WORKER}: execute={args.execute}, code={args.code}, platform={settings.platform},"
        f" emails via {BASE_URL}"
    )
    try:
        while True:
            job = run_one(db.jobs, handlers, WORKER, on_give_up=give_up)
            if job is not None:
                print(f"[{datetime.now(UTC):%H:%M:%S}] job {job.id} {job.kind} try {job.attempts}")
                continue
            if args.once:
                break
            time.sleep(args.every)
    except KeyboardInterrupt:
        print("stopped")
