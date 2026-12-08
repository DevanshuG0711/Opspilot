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

    config = {"configurable": {"thread_id": sys.argv[1]}}
    history = list(saver.list(config))  # newest first
    if not history:
        sys.exit(f"no checkpoints for thread {sys.argv[1]!r}")

    for cp in reversed(history):  # print oldest first, like a timeline
        values = cp.checkpoint["channel_values"]
        messages = values.get("messages", [])
        last = type(messages[-1]).__name__ if messages else "-"
        step, source = cp.metadata["step"], cp.metadata["source"]
        print(
            f"step {step:>2}  {source:6} messages={len(messages):>2} "
            f"agent_steps={values.get('steps', '-')}  last={last}"
        )

    final = history[0].checkpoint["channel_values"]["messages"][-1]
    print("\nfinal answer, loaded from Postgres:\n" + final.text)
