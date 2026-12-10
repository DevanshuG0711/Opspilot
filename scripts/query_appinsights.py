"""Smoke test for R1b: read our services' telemetry back from App Insights.

Usage: python scripts/query_appinsights.py [minutes]
Window: since the local platform started (or the last N minutes, default 60).
Needs APPINSIGHTS_RESOURCE_ID in .env. First run opens your browser to sign in (once).
"""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.adapters.executor.local import LocalPlatform
from app.adapters.telemetry.appinsights import build_appinsights_telemetry
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.core.config import get_settings

end = datetime.now(UTC)
started = LocalPlatform().load().get("started_at")
if len(sys.argv) > 1 or not started:
    start = end - timedelta(minutes=int(sys.argv[1]) if len(sys.argv) > 1 else 60)
else:
    start = datetime.fromisoformat(started)

telemetry = build_appinsights_telemetry(get_settings(), Path("data/deploys.jsonl"), start, end)
print("window:", telemetry.window)
for service in sorted(KNOWN_SERVICES):
    print(f"\n== {service} ==")
    print("metrics:", json.dumps(telemetry.get_metrics(service)))
    for line in telemetry.get_logs(service, limit=4):
        print("log:", json.dumps(line))
