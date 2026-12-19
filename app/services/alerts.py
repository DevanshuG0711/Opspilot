"""Alert from symptoms (R2b): what the investigation is told about a new incident.

Built ONLY from numbers, status codes, endpoint names and allowlisted service names, never from
log or exception text. Log text is written by whoever sends requests (an attacker too), so the
agents read it later through their tools, as data, never inside the alert they act on.
"""

import re

from app.domain.code import VERSION
from app.domain.incidents import IncidentRecord

SAFE_ENDPOINT = re.compile(r"^[A-Z]{3,7} /[A-Za-z0-9_\-./{}]{0,100}$")  # e.g. "POST /orders"


def symptoms(record: IncidentRecord, known_services: set[str]) -> list[str]:
    """What users felt, one line per paging problem: numbers, codes and checked names only."""
    lines = []
    for t in record.paging:
        p = t.problem
        if p.service not in known_services:
            continue
        endpoint = p.signature if SAFE_ENDPOINT.match(p.signature) else "an endpoint"
        rate = p.server_errors / p.total if p.total else 1.0
        codes = " ".join(c for c in p.codes if c.isdigit())
        lines.append(
            f"{p.service}: {endpoint}: {p.server_errors} of {p.total} requests got server "
            f"errors ({rate:.0%}), status codes {codes}"
        )
    return lines


def build_alert(
    record: IncidentRecord, calls: list[tuple[str, str]], known_services: set[str]
) -> dict | None:
    """None when there is nothing we may investigate (no paging problem on a known service)."""
    paging = [t.problem for t in record.paging if t.problem.service in known_services]
    if not paging:
        return None
    services = [s for s in record.services if s in known_services]
    # the service users talk to: a paging service that no other service in this incident calls
    called = {callee for caller, callee in calls if caller in services}
    entry = next((p.service for p in paging if p.service not in called), paging[0].service)

    watched = len(record.problems) - len(record.paging)
    summary = f"{entry}: users are getting server errors since {record.first_seen:%H:%M} UTC"
    guarded = deploy_guard_lines(record, known_services)
    if guarded:
        summary += "; they started right after a deploy (deploy guard)"
    alert = {
        "id": record.id,
        "service": entry,
        "severity": "high",
        "summary": summary,
        "symptoms": symptoms(record, known_services),
        "services_involved": services,
        "note": f"{watched} more error signals (logs, exceptions) were seen on these services; "
        "read them with your tools.",
    }
    if guarded:
        alert["deploy_guard"] = guarded
    return alert


def deploy_guard_lines(record: IncidentRecord, known_services: set[str]) -> list[str]:
    """R7a: one line per endpoint the deploy guard paged. Checked fields only: allowlisted
    services, version pattern, endpoint pattern, numbers. A deploy note (DEPLOY_SUMMARY) is
    free text and stays out: the agents read deploys with their tools, as data."""
    lines = []
    for t in record.paging:
        d = t.deploy
        if d is None or d.service not in known_services or d.endpoint_service not in known_services:
            continue
        if not VERSION.match(d.version):
            continue
        before = (
            f" (before: {d.previous_version})" if VERSION.match(d.previous_version or "") else ""
        )
        endpoint = d.endpoint if SAFE_ENDPOINT.match(d.endpoint) else "an endpoint"
        lines.append(
            f"{d.service} {d.version}{before} deployed at {d.deployed_at:%H:%M} UTC; then"
            f" {d.endpoint_service} {endpoint}: 5xx {d.before.server_errors} of {d.before.total}"
            f" in the 15 min before -> {d.after.server_errors} of {d.after.total} after"
        )
    return lines
