"""R2a: show what is failing in App Insights in the last N minutes, grouped. No LLM involved.

Usage: python scripts/detect.py [minutes]   (default 30)
Needs APPINSIGHTS_RESOURCE_ID and AZURE_TENANT_ID in .env; uses the cached browser sign-in.
"""

import sys
from datetime import UTC, datetime, timedelta

from app.adapters.telemetry.appinsights_problems import build_problem_source
from app.core.config import get_settings
from app.domain.problems import ProblemKind

minutes = int(sys.argv[1]) if len(sys.argv) > 1 else 30
end = datetime.now(UTC)
start = end - timedelta(minutes=minutes)
problems = build_problem_source(get_settings()).find_problems(start, end)

print(f"window: {start:%Y-%m-%d %H:%M} to {end:%H:%M} UTC, {len(problems)} problem(s)")
service = None
for p in problems:
    if p.service != service:
        service = p.service
        print(f"\n{service}")
    count = f"{p.count}/{p.total}" if p.total else str(p.count)
    extra = "codes " + " ".join(p.codes) if p.codes else ""
    if p.kind == ProblemKind.EXCEPTIONS:  # the type alone says little: add one example message
        extra = " ".join(p.sample.split())
    seen = f"{p.first_seen:%H:%M}-{p.last_seen:%H:%M}"
    print(f"  {p.kind:<15} {count:>7}  {seen}  {p.signature[:60]:<60}  {extra[:60]}")
