"""Safety gate: plain-code rules every proposed action must pass. No LLM involved.

The LLMs propose an action; this code decides whether it may even be shown to a human
for approval (Step 3). An LLM can be confused or prompt-injected; these rules cannot.
"""

from collections.abc import Callable, Iterable
from typing import Literal, TypedDict

from pydantic import ValidationError

from app.domain.actions import ActionReport, ActionType, ProposedAction
from app.tools.interfaces import TelemetryReader

DASHES = "‐‑‒–—−"


class GateDecision(TypedDict):
    status: Literal["no_action", "needs_approval", "blocked"]
    reasons: list[str]  # why it was blocked; empty when it passed


Gate = Callable[[dict], GateDecision]  # (report as dict) -> decision


def clean(name: str) -> str:
    """'Payments‑API ' -> 'payments-api': models sometimes write fancy dashes or capitals."""
    for ch in DASHES:
        name = name.replace(ch, "-")
    return name.strip().lower()


def check_rollback(action: ProposedAction, deploys: list[dict]) -> list[str]:
    """Only one step back from the version running now, to the version it replaced."""
    if not deploys:
        return [f"no deploy history for {action.service}: nothing to roll back"]
    if not action.to_version:
        return ["a rollback needs a to_version"]
    current = max(deploys, key=lambda d: d["ts"])
    if action.to_version != current["previous_version"]:
        allowed = f"{current['version']} to {current['previous_version']}"
        return [f"{action.service} can only roll back from {allowed}, not to {action.to_version}"]
    return []


def check_action(
    report: dict, known_services: Iterable[str], telemetry: TelemetryReader
) -> GateDecision:
    try:
        parsed = ActionReport.model_validate(report)  # the action part: old reports pass too
    except ValidationError as exc:  # e.g. an action type outside the catalog
        return {"status": "blocked", "reasons": [f"report breaks the schema: {exc.errors()[0]}"]}

    action = parsed.action
    if action.type == ActionType.INVESTIGATE_FURTHER:
        return {"status": "no_action", "reasons": []}  # nothing to approve or execute

    service = clean(action.service)
    if service not in set(known_services):  # allowlist: also stops path tricks like '../x'
        return {"status": "blocked", "reasons": [f"unknown service {action.service!r}"]}
    action = action.model_copy(update={"service": service})

    reasons = []
    if service != clean(parsed.root_cause_service):
        reasons.append(
            f"action targets {service} but the root cause is {parsed.root_cause_service}"
        )
    if action.type == ActionType.ROLLBACK:
        reasons += check_rollback(action, telemetry.get_deploys(service))
    elif action.to_version:
        reasons.append(f"to_version is only allowed for a rollback, not {action.type.value}")

    if reasons:
        return {"status": "blocked", "reasons": reasons}
    return {"status": "needs_approval", "reasons": []}


def make_gate(known_services: Iterable[str], telemetry: TelemetryReader) -> Gate:
    """Bind the allowlist and deploy history; the graph only passes the report."""
    services = set(known_services)
    return lambda report: check_action(report, services, telemetry)
