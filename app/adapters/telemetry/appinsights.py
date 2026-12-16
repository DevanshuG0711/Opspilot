"""Reads telemetry from Azure App Insights with KQL (R1b). Same interface as LocalTelemetry,
so the agents do not change: they cannot tell files from the cloud.

Logs come from `traces`, metrics from `requests` + `customMetrics`. App Insights does not know
about deploys: deploy history comes from a file, or (R4c) from Container Apps revisions.
"""

import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from app.adapters.telemetry.local import KNOWN_SERVICES

# Belt and braces before a name goes into KQL: on the allowlist AND plain characters only.
SAFE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
LEVELS = {0: "DEBUG", 1: "INFO", 2: "WARN", 3: "ERROR", 4: "CRITICAL"}
NOISE_PREFIXES = ("code.", "_MS.")  # attributes the exporter adds; not part of our log line
NOISE_FIELDS = {"logger_name"}

LOGS = """traces
| where cloud_RoleName == '{service}'
| top {limit} by timestamp desc
| project timestamp, severityLevel, message, application_Version, customDimensions"""

# sum(itemCount), not count(): right even when an app samples (one row = itemCount requests)
REQUESTS = """requests
| where cloud_RoleName == '{service}'
| summarize requests = sum(itemCount),
            errors = sumif(itemCount, toint(resultCode) >= 500),
            avg_latency_ms = round(avg(duration), 1),
            version = take_any(application_Version)"""

GAUGES = """customMetrics
| where cloud_RoleName == '{service}'
| summarize arg_max(timestamp, value), peak = max(value) by name"""

RunQuery = Callable[[str], list[dict]]  # KQL text -> rows as dicts (window fixed)
Deploys = Callable[[str], list[dict]]  # service -> its deploy records, oldest first
RunWindowQuery = Callable[[str, datetime, datetime], list[dict]]  # KQL, start, end -> rows


def make_kql_client(credential, resource_id: str) -> RunWindowQuery:
    """The only Azure-specific part: run KQL on one App Insights resource, any time window."""
    from azure.monitor.query import LogsQueryClient, LogsQueryStatus

    client = LogsQueryClient(credential)

    def run(query: str, start: datetime, end: datetime) -> list[dict]:
        result = client.query_resource(resource_id, query, timespan=(start, end))
        if result.status != LogsQueryStatus.SUCCESS:  # partial or failed: do not guess
            raise RuntimeError(f"App Insights query failed: {result.partial_error}")
        table = result.tables[0]
        return [dict(zip(table.columns, row, strict=True)) for row in table.rows]

    return run


def make_query_runner(credential, resource_id: str, start: datetime, end: datetime) -> RunQuery:
    """Same client, one fixed window: what an investigation of one incident needs."""
    kql = make_kql_client(credential, resource_id)
    return lambda query: kql(query, start, end)


def as_dict(value) -> dict:
    if isinstance(value, dict):
        return value
    return json.loads(value) if value else {}


class AppInsightsTelemetry:
    """TelemetryReader backed by App Insights. Read-only: it only ever runs KQL queries."""

    def __init__(self, run_query: RunQuery, deploys: Path | Deploys, window: str = ""):
        self.run_query = run_query
        # a scenario file, or any function service -> deploy records (R4c: revisions)
        self.deploys = file_deploys(deploys) if isinstance(deploys, str | Path) else deploys
        self.window = window  # shown to the agent, e.g. "2026-12-10 08:00 to 08:30 UTC"

    def _check(self, service: str) -> None:
        if service not in KNOWN_SERVICES or not SAFE_NAME.match(service):
            raise ValueError(f"unknown service '{service}'. Known: {sorted(KNOWN_SERVICES)}")

    def get_logs(self, service: str, limit: int = 30) -> list[dict]:
        self._check(service)
        rows = self.run_query(LOGS.format(service=service, limit=int(limit)))
        lines = []
        for r in reversed(rows):  # oldest first, like a log file
            fields = {
                k: v for k, v in as_dict(r["customDimensions"]).items()
                if not k.startswith(NOISE_PREFIXES) and k not in NOISE_FIELDS
            }  # fmt: skip
            lines.append(
                {
                    "ts": str(r["timestamp"]),
                    "level": LEVELS.get(r["severityLevel"], str(r["severityLevel"])),
                    "service": service,
                    "version": r["application_Version"],
                    "message": r["message"],
                    **fields,
                }
            )
        return lines

    def get_metrics(self, service: str) -> dict:
        self._check(service)
        totals = (self.run_query(REQUESTS.format(service=service)) or [{}])[0]
        snapshot = {
            "service": service,
            "version": totals.get("version"),
            "window": self.window,
            "requests": totals.get("requests", 0),
            "errors": totals.get("errors", 0),
            "avg_latency_ms": totals.get("avg_latency_ms"),
        }
        for g in self.run_query(GAUGES.format(service=service)):
            if g["name"].startswith("_"):  # exporter-internal metrics, e.g. _APPRESOURCEPREVIEW_
                continue
            snapshot[g["name"]] = g["value"]  # latest value
            snapshot[f"{g['name']}_peak"] = g["peak"]  # highest value in the window
        return snapshot

    def get_deploys(self, service: str) -> list[dict]:
        self._check(service)  # before any file read or Azure call
        return self.deploys(service)


def file_deploys(path: Path | str) -> Deploys:
    """Deploy history from a JSON-lines file (local scenarios)."""

    def read(service: str) -> list[dict]:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        return [d for d in map(json.loads, filter(str.strip, lines)) if d["service"] == service]

    return read


def build_appinsights_telemetry(
    settings, deploys: Path | Deploys, start: datetime, end: datetime
) -> AppInsightsTelemetry:
    """Wire the real thing: browser sign-in once, then a cached login (app/adapters/azure_auth.py).
    No keys involved."""
    if not settings.appinsights_resource_id:
        raise RuntimeError("APPINSIGHTS_RESOURCE_ID is missing in .env")
    from app.adapters.azure_auth import build_credential

    credential = build_credential(settings.azure_tenant_id)
    run = make_query_runner(credential, settings.appinsights_resource_id, start, end)
    return AppInsightsTelemetry(run, deploys, f"{start:%Y-%m-%d %H:%M} to {end:%H:%M} UTC")
