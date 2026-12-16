import json

import pytest

from app.adapters.telemetry.appinsights import AppInsightsTelemetry

TRACES = [  # newest first, as `top ... by timestamp desc` returns them
    {
        "timestamp": "2026-12-10T07:49:40Z",
        "severityLevel": 3,
        "message": "worker ran out of memory and was restarted",
        "application_Version": "v1.4.2",
        "customDimensions": json.dumps(
            {
                "error": "out_of_memory",
                "memory_used_percent": "99",
                "code.lineno": "41",
                "logger_name": "fake_services.payments-api",
            }
        ),
    },
    {
        "timestamp": "2026-12-10T07:49:30Z",
        "severityLevel": 1,
        "message": "request handled",
        "application_Version": "v1.4.2",
        "customDimensions": {"status": "200"},  # already a dict: also fine
    },
]


class FakeAppInsights:
    """Answers by table name and remembers every KQL query it was given."""

    def __init__(self):
        self.queries = []

    def __call__(self, query):
        self.queries.append(query)
        if query.startswith("traces"):
            return TRACES
        if query.startswith("requests"):
            return [{"requests": 30, "errors": 7, "avg_latency_ms": 3.1, "version": "v1.4.2"}]
        if query.startswith("customMetrics"):
            return [
                {"name": "memory_used_percent", "value": 99.0, "peak": 99.0, "timestamp": "t"},
                {"name": "_APPRESOURCEPREVIEW_", "value": 0, "peak": 0, "timestamp": "t"},
            ]
        raise AssertionError(f"unexpected query: {query}")


@pytest.fixture
def telemetry(tmp_path):
    deploys = tmp_path / "deploys.jsonl"
    deploys.write_text(
        '{"service": "payments-api", "version": "v1.4.2"}\n'
        '{"service": "orders-api", "version": "v2.3.0"}\n'
    )
    return AppInsightsTelemetry(FakeAppInsights(), deploys, window="08:00 to 08:30 UTC")


def test_logs_look_like_the_local_log_lines_oldest_first(telemetry):
    logs = telemetry.get_logs("payments-api", limit=5)
    assert [line["message"] for line in logs] == [
        "request handled",
        "worker ran out of memory and was restarted",
    ]
    oom = logs[1]
    assert oom["level"] == "ERROR"
    assert oom["error"] == "out_of_memory"
    assert oom["version"] == "v1.4.2"
    assert "code.lineno" not in oom and "logger_name" not in oom  # exporter noise dropped
    assert "| top 5 by timestamp desc" in telemetry.run_query.queries[0]


def test_metrics_combine_request_counts_and_gauges(telemetry):
    m = telemetry.get_metrics("payments-api")
    assert m["requests"] == 30 and m["errors"] == 7
    assert m["memory_used_percent"] == 99.0
    assert m["memory_used_percent_peak"] == 99.0
    assert not any(k.startswith("_") for k in m)  # exporter-internal metric dropped
    assert m["window"] == "08:00 to 08:30 UTC"  # the agent knows what period it looks at


def test_deploys_still_come_from_the_file(telemetry):
    assert telemetry.get_deploys("orders-api") == [{"service": "orders-api", "version": "v2.3.0"}]


def test_deploys_can_come_from_any_source_but_names_are_checked_first():
    asked = []

    def revisions(service):  # R4c: Container Apps revisions in Azure
        asked.append(service)
        return [{"service": service, "version": "v1.4.2"}]

    telemetry = AppInsightsTelemetry(FakeAppInsights(), revisions)
    assert telemetry.get_deploys("payments-api") == [
        {"service": "payments-api", "version": "v1.4.2"}
    ]
    with pytest.raises(ValueError):
        telemetry.get_deploys("../secrets")
    assert asked == ["payments-api"]  # the bad name never reached Azure


def test_unknown_or_tricky_names_never_reach_kql(telemetry):
    for bad in ("billing-api", "payments-api' | union secrets | where '1'=='1", "../x"):
        with pytest.raises(ValueError):
            telemetry.get_logs(bad)
    assert telemetry.run_query.queries == []  # nothing was sent to App Insights
