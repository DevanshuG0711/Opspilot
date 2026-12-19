"""R6f: follow each code fix after its pull request: released? deployed? did the failure stay gone?

Usage:
    python scripts/check_fix.py [incident-id ...] [--every S]
Without ids it checks every recent incident with an opened pull request that has not reached a
final stage (verified, came_back). The result is saved on the incident (`fix_loop`) and shown
on its page. Read-only everywhere else: deploy history, the release's file list and incidents.

Deploys: PLATFORM=containerapps -> Azure revisions (CONTAINER_APPS_RESOURCE_GROUP; the
subscription comes from APPINSIGHTS_RESOURCE_ID); else data/scenarios/$OPSPILOT_SCENARIO.
"""

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.code.factory import build_code_reader
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.core.config import get_settings
from app.domain.fixes import fix_thread
from app.persistence.investigations import read_fix
from app.persistence.stores import open_stores
from app.services.code_fix import repro_test_path
from app.services.fix_loop import FINAL, fix_loop

parser = argparse.ArgumentParser()
parser.add_argument("incidents", nargs="*", help="incident ids (default: all open fix loops)")
parser.add_argument("--every", type=int, help="repeat every S seconds")
args = parser.parse_args()

settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set")
code = build_code_reader(settings, KNOWN_SERVICES)
if code is None:
    sys.exit("no code source: set CODE_REPO (GitHub) or keep data/customer_code")
if settings.platform == "containerapps":
    from app.adapters.executor.container_apps import build_container_apps

    deploys = build_container_apps(settings).deploys
else:
    scenario = os.getenv("OPSPILOT_SCENARIO", "")
    path = Path("data/scenarios") / scenario / "deploys.jsonl"
    if not scenario or not path.exists():
        sys.exit("set PLATFORM=containerapps, or OPSPILOT_SCENARIO to a scenario folder")

    def deploys(service: str) -> list[dict]:
        rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]
        return [d for d in rows if d["service"] == service]


def carries(service: str, test: str):
    """Does release `version` of `service` contain OpsPilot's test file? A release without a tag
    (ValueError) does not; a GitHub outage raises and the check simply runs again later."""
    seen: dict[str, bool] = {}

    def check(version: str) -> bool:
        if version not in seen:
            try:
                seen[version] = test in code.files(service, version)
            except ValueError:
                seen[version] = False
        return seen[version]

    return check


def check_all(db) -> None:
    now = datetime.now(UTC)
    others = db.incidents.recent(200)
    records = [db.incidents.get(i) for i in args.incidents] if args.incidents else others
    for record in records:
        if record is None:
            continue
        state = read_fix(db.saver, fix_thread(record.id)) or {}
        pr = state.get("pull_request") or {}
        if pr.get("status") != "done":
            if args.incidents:
                print(f"{record.id}: no pull request was opened for it")
            continue
        if not args.incidents and (record.fix_loop or {}).get("stage") in FINAL:
            continue
        service = state["fix"]["service"]
        decided_at = datetime.fromisoformat(state["approval"]["at"])
        result = fix_loop(
            record,
            decided_at,
            deploys(service),
            carries(service, repro_test_path(record.id)),
            others,
            now,
        )
        result |= {"pull_request": pr.get("url"), "number": pr.get("number")}
        fresh = db.incidents.get(record.id)  # the watch loop may have updated it meanwhile
        fresh.fix_loop = result
        db.incidents.save(fresh)
        print(f"{record.id}: {result['stage']} - {result['detail']} (PR #{pr.get('number')})")


with open_stores(settings.database_url.get_secret_value()) as db:
    while True:
        check_all(db)
        if not args.every:
            break
        time.sleep(args.every)
