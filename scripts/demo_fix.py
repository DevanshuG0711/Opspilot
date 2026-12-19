"""R6e: try the code-fix flow end to end WITHOUT breaking anything live.

Usage:
    python scripts/demo_fix.py <scenario> [--report benchmarks/<file>.json]
    python scripts/worker.py --once --code --fix      (Docker running; reproduce, fix, email)
    then open the page, decide on the "Code fix", and run the worker once more (opens the PR)

It saves a demo incident (status resolved, so the watch loop never touches it) and queues a
`code_fix` job with the report OpsPilot wrote for that scenario in a saved `--code` benchmark
(no new investigation, no LLM call here). The worker reads the scenario's deploy history from
data/scenarios/<scenario>/deploys.jsonl.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from app.core.config import get_settings
from app.domain.incidents import IncidentRecord, IncidentStatus
from app.persistence.stores import open_stores
from app.services.incidents import new_id

parser = argparse.ArgumentParser()
parser.add_argument("scenario")
parser.add_argument("--report", help="a saved benchmark file with code reports")
args = parser.parse_args()


def saved_report(scenario: str, path: str | None) -> tuple[dict, str]:
    files = [Path(path)] if path else sorted(Path("benchmarks").glob("*-code-*.json"))[::-1]
    for file in files:
        for row in json.loads(file.read_text(encoding="utf-8"))["rows"]:
            report = row.get("report") or {}
            if row["scenario"] == scenario and report.get("code_locations"):
                return report, file.name
    sys.exit(f"no saved code report for {scenario}: run run_benchmark.py multi --code first")


settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set: incidents and jobs live in Postgres")
# the Azure worker runs without --fix: a code_fix job queued in the cloud database would fail
if urlparse(settings.database_url.get_secret_value()).hostname not in ("127.0.0.1", "localhost"):
    sys.exit("demo_fix.py is for the local Docker Postgres only (DATABASE_URL on 127.0.0.1)")
report, source = saved_report(args.scenario, args.report)
now = datetime.now(UTC)
record = IncidentRecord(
    services=sorted({c["service"] for c in report["code_locations"]}),
    problems=[],
    first_seen=now,
    last_seen=now,
    id=new_id(now),
    status=IncidentStatus.RESOLVED,  # a demo: never merged with a real failure by the watch loop
    opened_at=now,
    resolved_at=now,
)
with open_stores(settings.database_url.get_secret_value()) as db:
    db.incidents.save(record)
    db.jobs.enqueue(
        "code_fix",
        {"incident_id": record.id, "report": report, "scenario": args.scenario},
        dedup_key=f"code_fix:{record.id}",
    )
print(f"demo incident {record.id} ({args.scenario}, report from {source}): code_fix queued")
print("next: python scripts/worker.py --once --code --fix")
