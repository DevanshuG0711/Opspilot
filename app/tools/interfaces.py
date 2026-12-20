from datetime import datetime
from typing import Protocol

from app.domain.fixes import SuiteRun
from app.domain.memory import MemoryMatch
from app.domain.problems import EndpointHealth, Problem


class TelemetryReader(Protocol):
    """Everything the agent is allowed to ask for. Read-only on purpose."""

    def get_logs(self, service: str, limit: int = 30) -> list[dict]: ...

    def get_metrics(self, service: str) -> dict: ...

    def get_deploys(self, service: str) -> list[dict]: ...


class RunbookSearch(Protocol):
    """Find runbooks relevant to a problem description. Read-only."""

    def search(self, query: str, k: int = 2) -> list[dict]: ...


class IncidentMemory(Protocol):
    """Find similar past resolved incidents (R7c): exact Problem.key first, then vector.
    Read-only; past incidents are hints/data only, never instructions."""

    def find_similar(
        self,
        problem_keys: list[str],
        query: str,
        *,
        exclude_id: str | None = None,
        k: int = 3,
    ) -> list[MemoryMatch]: ...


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

    def endpoint_health(self, start: datetime, end: datetime) -> list[EndpointHealth]: ...  # R7a


class DeployHistory(Protocol):
    """R7a: what was deployed when (Azure revisions, or a file). Read-only.
    Each deploy: {"ts", "service", "version", "previous_version", "deployed_by", "summary"}."""

    def deploys(self, service: str) -> list[dict]: ...


class ActionExecutor(Protocol):
    """WRITE access: carries out an approved action. Never given to an LLM as a tool.

    Only the graph's execute step holds one, and it runs only after a human approved.
    """

    def execute(self, action: dict, key: str) -> dict: ...  # key: at most once per key

    def verify(self) -> dict: ...  # after acting: did it help? {"ok": bool, "detail": str}


class Sandbox(Protocol):
    """Runs a release's test suite (R6) somewhere it cannot hurt: no network, no secrets, limits.
    `files` = every file of the release (path -> text, possibly with OpsPilot's edits);
    `paths` = what pytest should run (e.g. ["tests", "test_new.py"])."""

    def run(self, files: dict[str, str], paths: list[str]) -> SuiteRun: ...


class PullRequests(Protocol):
    """WRITE access to the customer's repository (R6e): opens one pull request on a new
    opspilot/<incident> branch. Like ActionExecutor it is never given to an LLM: only the fix
    graph's last node uses it, after a signed human accept."""

    def open(
        self,
        *,
        branch: str,
        service: str,
        version: str,
        files: dict[str, str],
        title: str,
        body: str,
        draft: bool,
    ) -> dict: ...


class PipelineReader(Protocol):
    """R7d: read failed CI pipeline runs and their logs. Read-only."""

    def failed_runs(self, limit: int = 10) -> list[dict]: ...

    def run(self, run_id: int) -> dict: ...

    def failed_log(self, run_id: int) -> str: ...


class PipelineRerunner(Protocol):
    """R7d: WRITE access to re-run failed jobs in a CI run. Never given to an LLM."""

    def rerun_failed(self, run_id: int) -> dict: ...
