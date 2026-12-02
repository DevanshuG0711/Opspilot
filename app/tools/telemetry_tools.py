import json

from langchain_core.tools import tool

from app.tools.interfaces import TelemetryReader


def make_telemetry_tools(reader: TelemetryReader) -> list:
    @tool
    def get_logs(service: str, limit: int = 30) -> str:
        """Most recent log lines (JSON) for a service: 'orders-api' or 'payments-api'."""
        return json.dumps(reader.get_logs(service, limit))

    @tool
    def get_metrics(service: str) -> str:
        """Metrics snapshot for a service: requests, errors, avg latency, disk usage."""
        return json.dumps(reader.get_metrics(service))

    @tool
    def get_deploys(service: str) -> str:
        """Deploy history for a service: version, previous version, who, and what changed."""
        return json.dumps(reader.get_deploys(service))

    return [get_logs, get_metrics, get_deploys]
