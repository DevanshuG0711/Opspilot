"""R2c: does triage page on what users feel and stay quiet on noise? Live, through App Insights.

Usage: python scripts/check_triage.py <name> [<name> ...] | all     (data/triage_scenarios/<name>/)
For each scenario: start the local platform, send its traffic, wait for App Insights, then
compare the incidents OpsPilot would open with the answer key in triage.json. No LLM involved.
"""

import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from app.adapters.executor.local import LocalPlatform
from app.adapters.telemetry.appinsights_problems import build_problem_source
from app.core.config import get_settings
from app.domain.problems import Decision
from app.services.incidents import group_incidents
from app.services.triage import triage

FOLDER = Path("data/triage_scenarios")
ORDERS = "http://127.0.0.1:8001"  # all traffic enters through orders-api, like real users
FIRST_LOOK, LOOK_AGAIN = 90, 45  # seconds: noise piles up, App Insights ingests (rows arrive late)


def send(traffic: dict[str, int]) -> None:
    with httpx.Client(timeout=5) as client:
        for target, count in traffic.items():
            method, path = target.split(" ", 1)
            for _ in range(count):
                try:
                    client.request(method, ORDERS + path)
                except httpx.HTTPError:
                    pass  # a timeout is also something users feel; App Insights records it
                time.sleep(0.1)


def look(source, start: datetime):
    end = datetime.now(UTC)
    triaged = triage(source.find_problems(start, end))
    calls = source.find_calls(end - timedelta(days=1), end)
    found = [
        {"services": i.services, "paging": sorted(t.problem.key for t in i.paging)}
        for i in group_incidents(triaged, calls)
    ]
    return triaged, sorted(found, key=json.dumps)


def check(name: str, platform: LocalPlatform, source) -> bool:
    folder = FOLDER / name
    plan = json.loads((folder / "triage.json").read_text(encoding="utf-8"))
    expected = sorted(plan["expected_incidents"], key=json.dumps)
    platform.up(name, json.loads((folder / "platform.json").read_text(encoding="utf-8")))
    start = datetime.fromisoformat(platform.load()["started_at"])  # only this run's data
    try:
        send(plan["traffic"])
        for attempt in range(3):
            time.sleep(FIRST_LOOK if attempt == 0 else LOOK_AGAIN)
            triaged, found = look(source, start)
            if found == expected:
                break
    finally:
        platform.down()

    ok = found == expected
    print(f"\n=== {name}: {'PASS' if ok else 'FAIL'} ===  {plan['about']}")
    for t in triaged:
        tag = "PAGE " if t.decision == Decision.PAGE else "watch"
        print(f"  {tag} {t.problem.service:<13} {t.problem.kind:<15} {t.problem.count:>4}  "
              f"{t.problem.signature[:60]}")  # fmt: skip
    print("  expected:", json.dumps(expected))
    print("  found:   ", json.dumps(found))
    return ok


names = sys.argv[1:] or ["all"]
if names == ["all"]:
    names = sorted(p.name for p in FOLDER.iterdir() if (p / "triage.json").exists())
settings = get_settings()
platform, source = LocalPlatform.from_settings(settings), build_problem_source(settings)
results = {name: check(name, platform, source) for name in names}
print(f"\nTRIAGE CHECK: {sum(results.values())}/{len(results)} passed", results)
