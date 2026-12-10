"""R1c: record scenarios through App Insights into data/live_scenarios/<name>/ (snapshots).

Usage: python scripts/record_live.py all | <scenario> [<scenario> ...]

For each scenario: start the services with its fault (platform.json), send 30 orders, wait until
App Insights has the data, then save exactly what OpsPilot reads from App Insights (logs, metrics)
next to the scenario's alert, deploys and answer key. Benchmarks then read the snapshot with
LocalTelemetry: same input every run, no live queries, no retention limit.
"""

import json
import shutil
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.executor.local import LocalPlatform
from app.adapters.telemetry.appinsights import build_appinsights_telemetry
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.core.config import get_settings

SOURCE, TARGET = Path("data/scenarios"), Path("data/live_scenarios")
ORDERS = 30
KEEP_LOGS = 200  # agents read the last 30 by default; keep more like a real log store
COPY = ("alert.json", "answer.json", "deploys.jsonl", "platform.json")
POLL_SECONDS, MAX_POLLS = 20, 30  # up to 10 minutes for ingestion
SETTLE_SECONDS = 60  # requests arrive first; give traces and metrics time to catch up


def wait_for_ingestion(settings, deploys: Path, start: datetime):
    for attempt in range(MAX_POLLS):
        live = build_appinsights_telemetry(settings, deploys, start, datetime.now(UTC))
        counts = {s: live.get_metrics(s)["requests"] for s in sorted(KNOWN_SERVICES)}
        print(
            f"    after {attempt * POLL_SECONDS:>3}s: requests in App Insights {counts}", flush=True
        )
        if min(counts.values()) >= ORDERS - 2:
            time.sleep(SETTLE_SECONDS)
            return build_appinsights_telemetry(settings, deploys, start, datetime.now(UTC))
        time.sleep(POLL_SECONDS)
    raise RuntimeError("App Insights did not receive the data in time")


def record(name: str, settings) -> None:
    src, dst = SOURCE / name, TARGET / name
    print(f"== {name}", flush=True)
    platform = LocalPlatform.from_settings(settings)
    platform.up(name, json.loads((src / "platform.json").read_text(encoding="utf-8")))
    statuses = platform.probe(orders=ORDERS)
    print("    orders:", dict(sorted(Counter(statuses).items())), flush=True)
    time.sleep(15)  # the last telemetry batches leave the services
    platform.down()
    start = datetime.fromisoformat(platform.load()["started_at"])

    live = wait_for_ingestion(settings, src / "deploys.jsonl", start)
    dst.mkdir(parents=True, exist_ok=True)
    for service in sorted(KNOWN_SERVICES):
        lines = live.get_logs(service, limit=KEEP_LOGS)
        (dst / f"{service}.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
        )
        metrics = json.dumps(live.get_metrics(service), indent=2)
        (dst / f"metrics_{service}.json").write_text(metrics, encoding="utf-8")
    for file in COPY:
        shutil.copy(src / file, dst / file)
    window = {"start": start.isoformat(), "window": live.window, "orders": statuses}
    (dst / "window.json").write_text(json.dumps(window, indent=2), encoding="utf-8")

    # Honest check: did the cloud data keep the evidence the answer key expects?
    answer = json.loads((src / "answer.json").read_text(encoding="utf-8"))
    data = " ".join(
        (dst / f).read_text(encoding="utf-8")
        for f in ("orders-api.jsonl", "payments-api.jsonl")
        + tuple(f"metrics_{s}.json" for s in KNOWN_SERVICES)
    ).lower()
    missing = [k for k in answer["evidence_keywords"] if k.lower() not in data]
    print(f"    saved {dst} | evidence missing from cloud data: {missing or 'none'}", flush=True)


if __name__ == "__main__":
    names = sys.argv[1:]
    if not names:
        sys.exit(__doc__)
    if names == ["all"]:
        names = sorted(p.name for p in SOURCE.iterdir() if (p / "platform.json").exists())
    settings = get_settings()
    if not settings.applicationinsights_connection_string:
        sys.exit("APPLICATIONINSIGHTS_CONNECTION_STRING missing in .env")
    for name in names:
        record(name, settings)
