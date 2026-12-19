"""R2d/R3: OpsPilot's watch loop. Each cycle: detect -> triage -> group -> track (dedup) -> alert,
and with --investigate a job for each new incident, carried out by scripts/worker.py.

Usage:
    python scripts/watch.py --once                  one cycle, then stop
    python scripts/watch.py                         a cycle every 5 minutes until Ctrl+C
    options: --every SECONDS (300)  --window MINUTES (15)  --no-db (incidents kept in memory)
             --investigate   queue an investigation per new incident (needs Postgres); the
             worker runs it, emails, and it pauses for an approver on the web page
             --deploys FILE  deploy history for the R7a deploy guard (PLATFORM=containerapps:
             Azure revisions, no file needed); --no-guard turns the guard off
The window is longer than the cycle on purpose: rows reach App Insights late, so every minute is
looked at more than once. Dedup makes that safe.
"""

import argparse
import json
import sys
import time
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

from app.adapters.deploys import build_deploy_history
from app.adapters.telemetry.appinsights_problems import build_problem_source
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.core.config import get_settings
from app.domain.problems import Decision
from app.persistence.incidents import InMemoryIncidentStore
from app.persistence.stores import open_stores
from app.services.alerts import build_alert
from app.services.deploy_guard import guard
from app.services.incidents import QUIET, group_incidents, track
from app.services.triage import triage

parser = argparse.ArgumentParser()
parser.add_argument("--once", action="store_true")
parser.add_argument("--every", type=int, default=300, help="seconds between cycles")
parser.add_argument("--window", type=int, default=15, help="minutes looked at in each cycle")
parser.add_argument("--investigate", action="store_true")
parser.add_argument("--no-db", action="store_true")
parser.add_argument("--deploys", help="deploy history file (JSONL) for the deploy guard")
parser.add_argument("--no-guard", action="store_true", help="turn the R7a deploy guard off")
args = parser.parse_args()

settings = get_settings()
source = build_problem_source(settings)
history = None if args.no_guard else build_deploy_history(settings, args.deploys)
use_db = settings.database_url and not args.no_db
db_url = settings.database_url.get_secret_value() if use_db else None
if args.investigate and not db_url:
    sys.exit("--investigate needs DATABASE_URL: the worker takes its jobs from Postgres")


def queue_investigation(store, jobs, record, alert: dict) -> None:
    """Asked again on every cycle while the incident is open: the queue keeps one job per
    incident, so a crash between saving and queueing cannot lose the investigation."""
    if record.thread_id is None:
        record = record.model_copy(update={"thread_id": record.id})  # incident id = thread id
        store.save(record)
    job = {"incident_id": record.id, "alert": alert}
    if jobs.enqueue("investigate", job, dedup_key=f"investigate:{record.id}") is not None:
        print(f"    QUEUED investigation of {record.id} (python scripts/worker.py)")


def cycle(store, jobs) -> None:
    now = datetime.now(UTC)
    triaged = triage(source.find_problems(now - timedelta(minutes=args.window), now))
    calls = source.find_calls(now - timedelta(days=1), now)  # a day: the map outlives outages
    if history is not None:  # R7a: a fresh deploy that made an endpoint worse pages early
        triaged, verdicts = guard(source, history, KNOWN_SERVICES, calls, triaged, now)
        for v in verdicts:
            print(f"  GUARD {v['service']} {v['version']}: {v['status']} ({v['detail']})")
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
            queue_investigation(store, jobs, record, alert)
    for record in tracked.updated:
        alert = build_alert(record, calls, KNOWN_SERVICES) if args.investigate else None
        if alert:
            queue_investigation(store, jobs, record, alert)
            record = store.get(record.id)
        started = f", investigation {record.thread_id}" if record.thread_id else ""
        print(
            f"  open {record.id} [{', '.join(record.services)}]"
            f" last failure {record.last_seen:%H:%M:%S}{started}"
        )
    for record in tracked.resolved:
        print(f"  RESOLVED {record.id}: no failure for {QUIET.seconds // 60} minutes")


with open_stores(db_url) if db_url else nullcontext() as db:
    store = db.incidents if db else InMemoryIncidentStore()
    print(
        f"watching App Insights: window {args.window} min, every {args.every} s,"
        f" incidents in {type(store).__name__}, investigate={args.investigate},"
        f" deploy guard={'on' if history is not None else 'off'}"
    )
    try:
        while True:
            try:
                cycle(store, db.jobs if db else None)
            # on purpose: one bad cycle (network, KQL, LLM) must not kill the watcher
            except Exception as exc:  # noqa: BLE001
                print(f"  cycle failed, retrying next cycle: {type(exc).__name__}: {exc}")
            if args.once:
                break
            time.sleep(args.every)
    except KeyboardInterrupt:
        print("stopped")
