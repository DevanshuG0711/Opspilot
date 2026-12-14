"""Human approval: what the human is shown, and how their answer is read (fail-safe)."""

from datetime import UTC, datetime
from typing import TypedDict


class Approval(TypedDict):
    approved: bool
    by: str  # who decided: every write action needs a named person (audit trail)
    comment: str
    at: str  # UTC time of the decision


def approval_request(state: dict) -> dict:
    """Everything a human needs to judge the action, shown while the graph is paused."""
    report = state["report"]
    verdict = state.get("verdict")
    return {
        "kind": "ops_action",  # what is being decided; R6 adds "code_fix" (a pull request)
        "question": "Approve this action? Resume with approved=true/false and your name.",
        "action": report["action"],
        "root_cause_service": report["root_cause_service"],
        "evidence": report["evidence"],
        "answer": state["answer"],  # the full reasoning, so the human can disagree with it
        "critic_approved": verdict["approved"] if verdict else None,
    }


def parse_approval(raw) -> Approval:
    """Only an explicit `approved: True` with a name counts as yes. Anything else is a no.

    'yes', 'true', 1, a missing name or a malformed payload all mean: do not act.
    """
    data = raw if isinstance(raw, dict) else {}
    by = str(data.get("by") or "").strip()
    return {
        "approved": data.get("approved") is True and bool(by),
        "by": by,
        "comment": str(data.get("comment") or ""),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
