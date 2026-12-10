"""Read a saved investigation back from Postgres, in a different process from the one that ran it.

Usage:
    python scripts/show_thread.py               -> list recent thread ids
    python scripts/show_thread.py <thread_id>   -> show every checkpoint of that thread
"""

import sys

from app.core.config import get_settings
from app.persistence.checkpointer import open_checkpointer

settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL missing in .env")

with open_checkpointer(settings.database_url.get_secret_value()) as saver:
    if len(sys.argv) < 2:
        threads = []
        for cp in saver.list(None, limit=200):  # newest first, across all threads
            thread_id = cp.config["configurable"]["thread_id"]
            if thread_id not in threads:
                threads.append(thread_id)
        print("recent threads:", *threads[:10], sep="\n  ")
        sys.exit()

    # checkpoint_ns "" = the main graph only. Agents running inside a node (the specialists)
    # save their own checkpoints in the same thread under a different namespace.
    main = {"configurable": {"thread_id": sys.argv[1], "checkpoint_ns": ""}}
    history = list(saver.list(main))  # newest first
    if not history:
        sys.exit(f"no checkpoints for thread {sys.argv[1]!r}")
    everything = list(saver.list({"configurable": {"thread_id": sys.argv[1]}}))
    print(
        f"main graph: {len(history)} checkpoints | inner agents: {len(everything) - len(history)}"
    )

    for cp in reversed(history):  # print oldest first, like a timeline
        values = cp.checkpoint["channel_values"]
        step, source = cp.metadata["step"], cp.metadata["source"]
        if "findings" in values or "answer" in values:  # multi-agent thread
            names = [f["specialist"] for f in values.get("findings", [])]
            done = "yes" if values.get("answer") else "no"
            verdict = values.get("verdict")
            review = (
                f"  critic r{values['rounds']} approved={verdict['approved']}" if verdict else ""
            )
            report = values.get("report")
            action = f"  action={report['action']['type']}" if report else ""
            if values.get("decision"):
                action += f" gate={values['decision']['status']}"
            if values.get("approval"):
                ok = values["approval"]
                action += f" approved={ok['approved']} by={ok['by'] or '-'}"
            if values.get("execution"):
                ran = values["execution"]
                action += f" executed={ran['status']} verified={ran['verified']}"
            print(f"step {step:>2}  {source:6} findings={names}  answer={done}{review}{action}")
        else:  # single-agent thread
            messages = values.get("messages", [])
            last = type(messages[-1]).__name__ if messages else "-"
            print(
                f"step {step:>2}  {source:6} messages={len(messages):>2} "
                f"agent_steps={values.get('steps', '-')}  last={last}"
            )

    latest = history[0].checkpoint["channel_values"]
    messages = latest.get("messages", [])
    final = latest.get("answer") or (messages[-1].text if messages else "")
    if final:
        print("\nfinal answer, loaded from Postgres:\n" + final)
    else:
        print("\nno final answer saved: this investigation did not finish (it crashed or paused)")
    # A paused graph leaves an "__interrupt__" write on its newest checkpoint.
    if any(channel == "__interrupt__" for _, channel, _ in history[0].pending_writes or []):
        print(f"\nWAITING FOR APPROVAL: python scripts/approve.py {sys.argv[1]}")
