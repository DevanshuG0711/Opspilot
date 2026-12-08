from typing import Protocol


class TelemetryReader(Protocol):
    """Everything the agent is allowed to ask for. Read-only on purpose."""

    def get_logs(self, service: str, limit: int = 30) -> list[dict]: ...

    def get_metrics(self, service: str) -> dict: ...

    def get_deploys(self, service: str) -> list[dict]: ...


class RunbookSearch(Protocol):
    """Find runbooks relevant to a problem description. Read-only."""

    def search(self, query: str, k: int = 2) -> list[dict]: ...
