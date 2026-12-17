from datetime import datetime
from typing import Protocol

from app.domain.problems import Problem


class TelemetryReader(Protocol):
    """Everything the agent is allowed to ask for. Read-only on purpose."""

    def get_logs(self, service: str, limit: int = 30) -> list[dict]: ...

    def get_metrics(self, service: str) -> dict: ...

    def get_deploys(self, service: str) -> list[dict]: ...


class RunbookSearch(Protocol):
    """Find runbooks relevant to a problem description. Read-only."""

    def search(self, query: str, k: int = 2) -> list[dict]: ...


class CodeReader(Protocol):
    """The customer's source code at one released version (R5). Read-only.

    Adapters enforce the service allowlist, the version pattern and `allowed_path`
    (app/domain/code.py); paths are relative to the service's code root.
    """

    def files(self, service: str, version: str) -> list[str]: ...

    def text(self, service: str, version: str, path: str) -> str: ...


class ProblemSource(Protocol):
    """What is failing in a time window, grouped (R2a). Read-only. Feeds triage, not the LLM."""

    def find_problems(self, start: datetime, end: datetime) -> list[Problem]: ...

    def find_calls(
        self, start: datetime, end: datetime
    ) -> list[tuple[str, str]]: ...  # (caller, callee)


class ActionExecutor(Protocol):
    """WRITE access: carries out an approved action. Never given to an LLM as a tool.

    Only the graph's execute step holds one, and it runs only after a human approved.
    """

    def execute(self, action: dict, key: str) -> dict: ...  # key: at most once per key

    def verify(self) -> dict: ...  # after acting: did it help? {"ok": bool, "detail": str}
