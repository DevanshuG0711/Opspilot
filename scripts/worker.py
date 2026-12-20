"""R3: OpsPilot's worker. Takes jobs from the Postgres queue and carries them out:
    investigate  an incident (LLM; pauses at human approval)  -> then queues its email
    notify       email about an incident (Logic App, or logs/outbox.jsonl when none is set)
    resume       an approver's decision from the web page (the action runs only with --execute)

Usage:
    python scripts/worker.py [--once] [--execute] [--critic] [--code] [--every SECONDS]
    --once: run every job that is due, then stop.
    --code (R5e): the code specialist reads the running release's source: GitHub when
    CODE_REPO is set (tag <service>-<version>), else data/customer_code.
    --fix (R6e, needs Docker): when a report says the code must change, a `code_fix` job
    reproduces the problem with a test, writes a fix, tests both in the Docker sandbox and asks
    an approver (thread <incident>-fix). Accept opens a pull request with GITHUB_WRITE_TOKEN.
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
from app.adapters.code.github_pr import GitHubPullRequests
from app.adapters.executor.local import LocalExecutor, LocalPlatform
from app.adapters.notify.logic_apps import build_notifier
from app.adapters.sandbox.docker import DockerSandbox, docker_available
from app.adapters.telemetry.appinsights import build_appinsights_telemetry
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.agents.execution import make_execute
from app.agents.fix_flow import build_fix_graph
from app.core.config import get_settings
from app.domain.fixes import fix_thread
from app.evals.scoring import score_answer
from app.persistence.investigations import read_fix, read_investigation
from app.persistence.stores import open_stores
from app.services.code_fix import build_fix_flow, make_open_pr
from app.services.investigation import build_investigation, build_resume_graph
from app.services.notifications import build_email, build_fix_email
from app.worker.runner import run_one

parser = argparse.ArgumentParser()
parser.add_argument("--once", action="store_true")
parser.add_argument("--execute", action="store_true", help="carry out approved actions")
parser.add_argument("--critic", action="store_true")
parser.add_argument("--code", action="store_true", help="read the running source code (R5)")
parser.add_argument("--fix", action="store_true", help="reproduce + fix code problems (R6)")
parser.add_argument("--memory", action="store_true", help="search past incidents as hints (R7c)")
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


class DeployHistory:
    """All the code-fix flow needs from telemetry: a service's deploys (running version)."""

    def __init__(self, deploys):
        self._deploys = deploys

    def get_deploys(self, service: str) -> list[dict]:
        return self._deploys(service)


def file_deploys(path: Path):
    def read(service: str) -> list[dict]:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
        return [d for d in rows if d["service"] == service]

    return read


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
    from app.adapters.memory.factory import build_incident_memory
    from app.adapters.runbooks.factory import build_runbook_search

    model, runbooks = build_chat_model(settings), build_runbook_search(settings)
    memory = build_incident_memory(settings, db.incidents.connect) if args.memory else None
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
    if args.fix and not (code and docker_available()):
        sys.exit("--fix needs --code and a running Docker (the test sandbox)")
    write_token = settings.github_write_token
    prs = (
        GitHubPullRequests(settings.code_repo, KNOWN_SERVICES, write_token.get_secret_value())
        if args.fix and settings.code_repo and write_token
        else None
    )
    open_pr = make_open_pr(prs, db.executions, code, KNOWN_SERVICES) if prs else None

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
            memory=memory,
            problem_keys=[t.problem.key for t in record.paging],
            incident_id=record.id,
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
        if args.fix:  # the code_fix job checks whether the report asks for a code change
            db.jobs.enqueue(
                "code_fix", {"incident_id": record.id}, dedup_key=f"code_fix:{record.id}"
            )

    def code_fix(payload: dict) -> None:
        """R6e: reproduce -> fix -> ask an approver (paused in thread <incident>-fix)."""
        record = db.incidents.get(payload["incident_id"])
        report = payload.get("report")  # only scripts/demo_fix.py hands one in
        if report is None:
            inv = read_investigation(db.saver, record.thread_id) if record.thread_id else None
            report = (inv or {}).get("report") or {}
        if not report.get("change_code") or not report.get("code_locations"):
            print(f"  {record.id}: the report asks for no code change: no fix")
            return
        scenario = payload.get("scenario")
        if scenario and (SCENARIOS / scenario / "deploys.jsonl").exists():
            history = DeployHistory(file_deploys(SCENARIOS / scenario / "deploys.jsonl"))
        else:
            history = DeployHistory(deploys or file_deploys(deploys_file()))
        graph = build_fix_flow(
            model, code, DockerSandbox(), history, KNOWN_SERVICES,
            checkpointer=db.saver, prs=prs, ledger=db.executions,
        )  # fmt: skip
        config = {"configurable": {"thread_id": fix_thread(record.id)}}
        saved = graph.get_state(config)
        if saved.values and (not saved.next or any(t.interrupts for t in saved.tasks)):
            print(f"  {record.id}: code fix already made, nothing to redo")
            return
        print(f"  {record.id}: reproducing and fixing")
        state = graph.invoke(
            None if saved.values else {"incident_id": record.id, "report": report}, config
        )
        repro, fix = state.get("repro") or {}, state.get("fix") or {}
        print(f"    REPRO {'accepted' if repro.get('accepted') else 'not reproduced'}"
              f" after {len(repro.get('attempts', []))} tries")  # fmt: skip
        if fix:
            print(f"    FIX   {'accepted' if fix['accepted'] else 'no passing fix'}"
                  f" after {len(fix['attempts'])} tries")  # fmt: skip
        if fix.get("accepted"):
            print("    " + "\n    ".join(fix["diff"]))
            db.jobs.enqueue(
                "notify_fix", {"incident_id": record.id}, dedup_key=f"notify_fix:{record.id}"
            )

    def notify_fix(payload: dict) -> None:
        record = db.incidents.get(payload["incident_id"])
        email = build_fix_email(
            record, read_fix(db.saver, fix_thread(record.id)) or {}, BASE_URL, KNOWN_SERVICES
        )
        notifier.send(email)
        print(f"  {record.id}: email sent: {email['subject']}")

    def notify(payload: dict) -> None:
        record = db.incidents.get(payload["incident_id"])
        inv = read_investigation(db.saver, record.thread_id) if record.thread_id else None
        email = build_email(record, inv, BASE_URL, KNOWN_SERVICES)
        notifier.send(email)
        print(f"  {record.id}: email sent: {email['subject']}")

    def resume(payload: dict) -> None:
        config = {"configurable": {"thread_id": payload["thread_id"]}}
        if payload["thread_id"] == fix_thread(payload["incident_id"]):
            return resume_fix(payload, config)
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

    def resume_fix(payload: dict, config: dict) -> None:
        graph = build_fix_graph(_never, _never, open_pr, db.saver)  # nothing is redone
        saved = graph.get_state(config)
        if saved.next == ("human_approval",):
            state = graph.invoke(Command(resume=payload["answer"]), config)
        elif saved.next and open_pr:
            state = graph.invoke(None, config)  # crashed after the decision; ledger: once
        else:
            print(f"  {payload['incident_id']}: no code fix to resume (next: {saved.next})")
            return
        print(f"  {payload['incident_id']}: FIX DECISION {json.dumps(state['approval'])}")
        if "pull_request" in state:
            print(f"  {payload['incident_id']}: PULL REQUEST {json.dumps(state['pull_request'])}")
        elif state["approval"]["approved"] and not open_pr:
            print("    accepted, but no GITHUB_WRITE_TOKEN / --fix here: no pull request opened")

    handlers = {"investigate": investigate, "notify": notify, "resume": resume}
    if args.fix:
        handlers |= {"code_fix": code_fix, "notify_fix": notify_fix}
    return handlers, queue_email


def _never(*args):
    raise RuntimeError("a resume never reproduces or fixes again")


with open_stores(settings.database_url.get_secret_value()) as db:
    handlers, queue_email = make_handlers(db, build_notifier(settings))

    def give_up(job, error: str) -> None:
        print(f"  job {job.id} ({job.kind}) failed for good: {error}")
        if job.kind == "investigate":  # a human must still hear about the incident
            queue_email(job.payload["incident_id"])

    print(
        f"worker {WORKER}: execute={args.execute}, code={args.code}, fix={args.fix},"
        f" memory={args.memory}, platform={settings.platform},"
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
