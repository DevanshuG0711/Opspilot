"""Approve or reject a paused write action, from a separate process (needs Postgres).

Usage:
    python scripts/approve.py <thread_id>                                   -> show the request
    python scripts/approve.py <thread_id> approve --by NAME [--comment TEXT]
    python scripts/approve.py <thread_id> reject  --by NAME [--comment TEXT]
    add --execute to carry out an approved action on the local platform (as run_scenario did)

Resuming only re-runs the paused human_approval node: the investigation is not redone,
so the graph is rebuilt with placeholder functions that must never be called.
"""

import argparse
import json
import sys

from langgraph.types import Command

from app.adapters.executor.local import LocalExecutor, LocalPlatform
from app.agents.execution import make_execute
from app.agents.supervisor import build_supervisor
from app.core.config import get_settings
from app.persistence.checkpointer import open_checkpointer

parser = argparse.ArgumentParser()
parser.add_argument("thread_id")
parser.add_argument("decision", nargs="?", choices=["approve", "reject"])
parser.add_argument("--by", default="")
parser.add_argument("--comment", default="")
parser.add_argument("--execute", action="store_true")
args = parser.parse_args()

settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set: paused runs only survive in Postgres")


def not_on_resume(*_args):
    raise RuntimeError("only human_approval runs on resume; nothing else may run here")


with open_checkpointer(settings.database_url.get_secret_value()) as saver:
    config = {"configurable": {"thread_id": args.thread_id}}
    graph = build_supervisor(
        not_on_resume,
        not_on_resume,
        critique=not_on_resume,
        checkpointer=saver,
        finalize=not_on_resume,
        gate=not_on_resume,
        human_approval=True,
        execute=make_execute(LocalExecutor(LocalPlatform.from_settings(settings)))
        if args.execute
        else None,
    )
    state = graph.get_state(config)
    if state.next != ("human_approval",):
        sys.exit(f"thread {args.thread_id!r} is not waiting for approval (next: {state.next})")

    request = state.tasks[0].interrupts[0].value
    print(json.dumps({k: v for k, v in request.items() if k != "answer"}, indent=2))
    if not args.decision:
        sys.exit(0)  # only showing the request
    if not args.by.strip():
        sys.exit("--by NAME is required: every decision on a write action is signed")

    answer = {"approved": args.decision == "approve", "by": args.by, "comment": args.comment}
    result = graph.invoke(Command(resume=answer), config)
    print("APPROVAL", json.dumps(result["approval"]))
    if "execution" in result:
        print("EXECUTION", json.dumps(result["execution"]))
