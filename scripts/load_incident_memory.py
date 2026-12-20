"""R7c: backfill resolved investigated incidents into Postgres `incident_memory`.

Reads saved records (`incidents`, investigation checkpoints, execution ledger), builds compact
structured `MemoryEntry` values (no raw logs or `Problem.sample` text), and upserts them into
`incident_memory` with optional embeddings when Azure OpenAI embeddings are configured.

Usage:
    python scripts/load_incident_memory.py [--limit 200] [--no-embed] [--dry-run]
"""

import argparse
import sys

from app.adapters.memory.factory import build_incident_memory
from app.core.config import get_settings
from app.domain.incidents import IncidentStatus
from app.persistence.investigations import read_investigation
from app.persistence.stores import open_stores
from app.services.memory import build_memory_entry

parser = argparse.ArgumentParser()
parser.add_argument("--limit", type=int, default=200, help="max recent incidents to scan")
parser.add_argument("--no-embed", action="store_true", help="skip embeddings (exact keys only)")
parser.add_argument("--dry-run", action="store_true", help="print entries without writing")
args = parser.parse_args()

settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set")

with open_stores(settings.database_url.get_secret_value()) as db:
    memory = (
        None
        if args.dry_run
        else build_incident_memory(settings, db.incidents.connect, use_embeddings=not args.no_embed)
    )
    loaded = 0
    skipped = 0
    for record in db.incidents.recent(args.limit):
        if record.status != IncidentStatus.RESOLVED or not record.thread_id:
            skipped += 1
            continue
        inv = read_investigation(db.saver, record.thread_id)
        exec_row = db.executions.get(record.thread_id)
        entry = build_memory_entry(record, inv, exec_row)
        if entry is None:
            skipped += 1
            continue
        if args.dry_run:
            print(f"[dry-run] {entry.incident_id}: {entry.summary_text}")
        else:
            memory.upsert(entry)
            print(f"loaded {entry.incident_id} ({len(entry.problem_keys)} keys)")
        loaded += 1
    mode = "dry-run" if args.dry_run else ("exact+vector" if memory.embedder else "exact-only")
    print(f"done: loaded={loaded}, skipped={skipped}, mode={mode}")
