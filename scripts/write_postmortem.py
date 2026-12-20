"""R7b: generate an incident postmortem from saved OpsPilot records.

Facts always come straight from Postgres records (incident, investigation checkpoint, optional
code-fix checkpoint, execution ledger). The LLM only writes the explanation section, clearly
marked as AI-generated, unless `--no-llm` is passed.

Usage:
    python scripts/write_postmortem.py <incident-id> [--no-llm] [--out FILE] [--save]
"""

import argparse
import sys
from pathlib import Path

from app.agents.postmortem import make_postmortem_writer
from app.core.config import get_settings
from app.domain.fixes import fix_thread
from app.persistence.investigations import read_fix, read_investigation
from app.persistence.stores import open_stores
from app.services.postmortem import build_postmortem, render_markdown


def model_label(settings) -> str:
    if settings.llm_provider == "azure":
        return settings.azure_openai_deployment or "azure"
    if settings.llm_provider == "groq":
        return settings.groq_model
    return settings.llm_provider


parser = argparse.ArgumentParser()
parser.add_argument("incident_id", help="incident id, e.g. inc-20261220-1055-6b0b")
parser.add_argument("--no-llm", action="store_true", help="facts only, do not call the LLM")
parser.add_argument("--out", help="write the rendered Markdown to this file")
parser.add_argument("--save", action="store_true", help="save postmortem on the incident record")
args = parser.parse_args()

settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set")

writer = None
model_name = None
if not args.no_llm:
    from app.adapters.llm.factory import build_chat_model

    writer = make_postmortem_writer(build_chat_model(settings))
    model_name = model_label(settings)

with open_stores(settings.database_url.get_secret_value()) as db:
    record = db.incidents.get(args.incident_id)
    if record is None:
        sys.exit(f"no such incident: {args.incident_id}")
    inv = read_investigation(db.saver, record.thread_id) if record.thread_id else None
    fix = read_fix(db.saver, fix_thread(record.id))
    exec_row = db.executions.get(record.thread_id) if record.thread_id else None
    pm = build_postmortem(
        record,
        inv,
        fix,
        exec_row,
        writer=writer,
        model_name=model_name,
    )
    if args.save:
        fresh = db.incidents.get(record.id)  # watch/check_fix may have updated it meanwhile
        fresh.postmortem = pm.model_dump(mode="json")
        db.incidents.save(fresh)

md = render_markdown(pm)
if args.out:
    Path(args.out).write_text(md, encoding="utf-8")
    print(f"wrote {args.out}")
else:
    print(md)
