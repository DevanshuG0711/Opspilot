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
import sys
from datetime import UTC, datetime
from urllib.parse import urlparse

from app.core.config import get_settings
from app.domain.incidents import IncidentRecord, IncidentStatus
from app.evals.fix_grading import saved_code_report
from app.persistence.stores import open_stores
from app.services.incidents import new_id

parser = argparse.ArgumentParser()
parser.add_argument("scenario")
parser.add_argument("--report", help="a saved benchmark file with code reports")
args = parser.parse_args()


settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set: incidents and jobs live in Postgres")
# the Azure worker runs without --fix: a code_fix job queued in the cloud database would fail
if urlparse(settings.database_url.get_secret_value()).hostname not in ("127.0.0.1", "localhost"):
    sys.exit("demo_fix.py is for the local Docker Postgres only (DATABASE_URL on 127.0.0.1)")
found = saved_code_report(args.scenario, args.report)
if found is None:
    sys.exit(f"no saved code report for {args.scenario}: run run_benchmark.py multi --code")
report, source = found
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
