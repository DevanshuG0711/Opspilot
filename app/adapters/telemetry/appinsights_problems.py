"""Problem detector on App Insights (R2a): what is failing in a time window, grouped.

Fixed KQL queries, one per signal (+ endpoint health for the R7a deploy guard). Only the time window changes, and it travels as an
argument of the API call, never inside the query text: nothing from outside ever enters KQL.
"""

import json
from datetime import datetime

from app.adapters.telemetry.appinsights import RunWindowQuery
from app.domain.problems import EndpointHealth, Problem, ProblemKind

# Counting: sum(itemCount), never count(). An app that samples stores one row for several events
# and writes how many in itemCount (1 when nothing is sampled): the sum estimates the real count.
# App Insights stores `success` as the text "True"/"False"; =~ ignores case (and bools work too).
FAILED_REQUESTS = r"""requests
| extend is_failure = tostring(success) =~ "false"
| summarize total = sum(itemCount), failed = sumif(itemCount, is_failure),
            server_errors = sumif(itemCount, is_failure and toint(resultCode) >= 500),
            first_seen = minif(timestamp, is_failure), last_seen = maxif(timestamp, is_failure),
            codes = make_set_if(resultCode, is_failure)
            by service = cloud_RoleName, operation = name
| where failed > 0
| top 50 by failed desc"""

EXCEPTIONS = r"""exceptions
| summarize events = sum(itemCount), first_seen = min(timestamp), last_seen = max(timestamp),
            sample = take_any(outerMessage)
            by service = cloud_RoleName, signature = type
| top 50 by events desc"""

# Group by the message with ids and numbers masked ("order # for <id> took #ms"): works for any
# app without knowing its log fields. First line only, at most 150 characters.
ERROR_LOGS = r"""traces
| where severityLevel >= 3
| extend line = tostring(split(message, "\n")[0])
| extend line = replace_regex(line, @"[0-9a-fA-F]{8,}(-[0-9a-fA-F]{4,})*", "<id>")
| extend signature = substring(replace_regex(line, @"\d+", "#"), 0, 150)
| summarize events = sum(itemCount), first_seen = min(timestamp), last_seen = max(timestamp),
            sample = take_any(message)
            by service = cloud_RoleName, signature
| top 50 by events desc"""

# Who calls whom, learned from traces (App Insights' "application map"): an outgoing call in one
# service has the same id as the parent of the request it caused in the other service.
CALLS = r"""dependencies
| project id, caller = cloud_RoleName
| join kind=inner (requests | project operation_ParentId, callee = cloud_RoleName)
    on $left.id == $right.operation_ParentId
| where caller != callee
| summarize calls = count() by caller, callee"""

# R7a deploy guard: every endpoint's requests and 5xx in a window (healthy ones too: the "before"
# side of a comparison is usually all green).
ENDPOINT_HEALTH = r"""requests
| summarize total = sum(itemCount), server_errors = sumif(itemCount, toint(resultCode) >= 500)
            by service = cloud_RoleName, operation = name
| top 200 by total desc"""

KIND_ORDER = list(ProblemKind)


def as_list(value) -> list[str]:
    """KQL arrays (make_set) arrive as JSON text."""
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(v) for v in json.loads(value)] if value else []


class AppInsightsProblems:
    """ProblemSource backed by App Insights. Read-only: it only runs the three queries above."""

    def __init__(self, run: RunWindowQuery):
        self.run = run

    def find_problems(self, start: datetime, end: datetime) -> list[Problem]:
        problems = [
            Problem(
                service=r["service"],
                kind=ProblemKind.FAILED_REQUESTS,
                signature=r["operation"],
                count=r["failed"],
                total=r["total"],
                server_errors=r["server_errors"],
                codes=sorted(as_list(r["codes"])),
                first_seen=r["first_seen"],
                last_seen=r["last_seen"],
            )
            for r in self.run(FAILED_REQUESTS, start, end)
        ]
        for kind, query in (
            (ProblemKind.EXCEPTIONS, EXCEPTIONS),
            (ProblemKind.ERROR_LOGS, ERROR_LOGS),
        ):
            problems += [
                Problem(
                    service=r["service"],
                    kind=kind,
                    signature=r["signature"],
                    count=r["events"],
                    first_seen=r["first_seen"],
                    last_seen=r["last_seen"],
                    sample=r["sample"] or "",
                )
                for r in self.run(query, start, end)
            ]
        # per service: user impact first, then crashes, then logs; biggest first inside each
        return sorted(problems, key=lambda p: (p.service, KIND_ORDER.index(p.kind), -p.count))

    def find_calls(self, start: datetime, end: datetime) -> list[tuple[str, str]]:
        return [(r["caller"], r["callee"]) for r in self.run(CALLS, start, end)]

    def endpoint_health(self, start: datetime, end: datetime) -> list[EndpointHealth]:
        return [
            EndpointHealth(
                service=r["service"],
                endpoint=r["operation"],
                total=r["total"],
                server_errors=r["server_errors"],
            )
            for r in self.run(ENDPOINT_HEALTH, start, end)
        ]


def build_problem_source(settings) -> AppInsightsProblems:
    """Wire the real thing: the same cached browser sign-in as the investigation uses."""
    if not settings.appinsights_resource_id:
        raise RuntimeError("APPINSIGHTS_RESOURCE_ID is missing in .env")
    from app.adapters.azure_auth import build_credential
    from app.adapters.telemetry.appinsights import make_kql_client

    credential = build_credential(settings.azure_tenant_id)
    return AppInsightsProblems(make_kql_client(credential, settings.appinsights_resource_id))
