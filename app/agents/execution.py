"""Execution: carry out the approved action, then check that it actually helped."""

from typing import Literal, TypedDict

from app.tools.interfaces import ActionExecutor


class Execution(TypedDict):
    status: Literal["done", "already_attempted", "failed", "skipped"]
    detail: str
    verified: bool | None  # None = nothing was done, so nothing to check
    verification: str


def make_execute(executor: ActionExecutor):
    """Build the execute function the supervisor graph calls after a human approved."""

    def execute(action: dict, key: str) -> Execution:
        result = executor.execute(action, key)
        if result["status"] != "done":
            return {**result, "verified": None, "verification": ""}
        # Acting is not the goal; the incident being over is. A wrong action shows up here.
        check = executor.verify()
        return {**result, "verified": check["ok"], "verification": check["detail"]}

    return execute
