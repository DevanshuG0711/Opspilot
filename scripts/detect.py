"""R2a+R2b: what is failing in App Insights in the last N minutes, page or watch, incidents.
No LLM.

Usage: python scripts/detect.py [minutes]   (default 30)
Needs APPINSIGHTS_RESOURCE_ID and AZURE_TENANT_ID in .env; uses the cached browser sign-in.
"""

import sys
from datetime import UTC, datetime, timedelta

from app.adapters.telemetry.appinsights_problems import build_problem_source
from app.core.config import get_settings
from app.domain.problems import Decision, ProblemKind
from app.services.incidents import group_incidents
from app.services.triage import triage

minutes = int(sys.argv[1]) if len(sys.argv) > 1 else 30
end = datetime.now(UTC)
start = end - timedelta(minutes=minutes)
source = build_problem_source(get_settings())
problems = source.find_problems(start, end)
# who calls whom: read over at least a day, so the map exists even while a service is down now
calls = source.find_calls(end - timedelta(minutes=max(minutes, 1440)), end)
triaged = triage(problems)

print(f"window: {start:%Y-%m-%d %H:%M} to {end:%H:%M} UTC, {len(problems)} problem(s)")
service = None
for t in triaged:
    p = t.problem
    if p.service != service:
        service = p.service
        print(f"\n{service}")
    count = f"{p.count}/{p.total}" if p.total else str(p.count)
    extra = "codes " + " ".join(p.codes) if p.codes else ""
    if p.kind == ProblemKind.EXCEPTIONS:  # the type alone says little: add one example message
        extra = " ".join(p.sample.split())
    seen = f"{p.first_seen:%H:%M}-{p.last_seen:%H:%M}"
    tag = "PAGE " if t.decision == Decision.PAGE else "watch"
    print(f"  {tag} {p.kind:<15} {count:>7}  {seen}  {p.signature[:55]:<55}  {extra[:50]}")
    if t.decision == Decision.PAGE:
        print(f"        -> {t.reason}")

print(f"\ncalls: {', '.join(f'{a} -> {b}' for a, b in calls) or 'none seen'}")
incidents = group_incidents(triaged, calls)
print(f"INCIDENTS: {len(incidents)}")
for i in incidents:
    print(f"  [{', '.join(i.services)}] {i.first_seen:%m-%d %H:%M} to {i.last_seen:%m-%d %H:%M}")
    for t in i.paging:
        print(f"    page: {t.reason}")
    print(f"    evidence: {len(i.problems) - len(i.paging)} watched problem(s)")
