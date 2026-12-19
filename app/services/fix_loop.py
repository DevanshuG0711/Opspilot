"""R6f: after the pull request, did the fix reach production, and did the problem stay gone?

Everything here is worked out from data OpsPilot already reads; nothing is written anywhere:
- which release carries the fix: the first deploy (after the human's decision) whose release
  contains OpsPilot's test file `tests/test_opspilot_<incident>.py`. Whoever merges may squash,
  rebase or edit the fix: the test file travelling with it is what we look for, and the read
  token (Contents read) is enough to see it;
- whether the problem came back: a failure with the same `Problem.key` after that deploy, either
  in this incident (its last failure is later than the deploy) or in any later incident;
- verified: the fixed release is still the one running and has been quiet for VERIFY_AFTER.

    waiting_for_release -> deployed -> verified
                              +-> came_back      (the same failure after the fix: more work)
                              +-> not_running    (rolled back to a release without the fix)
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.incidents import IncidentRecord

VERIFY_AFTER = timedelta(minutes=30)


class FixLoopStage(StrEnum):
    NO_KEYS = "no_problem_keys"  # nothing paged in this incident: nothing to watch for
    WAITING = "waiting_for_release"
    DEPLOYED = "deployed"
    NOT_RUNNING = "not_running"
    CAME_BACK = "came_back"
    VERIFIED = "verified"


FINAL = {FixLoopStage.VERIFIED, FixLoopStage.CAME_BACK, FixLoopStage.NO_KEYS}


def _at(deploy: dict) -> datetime:
    return datetime.fromisoformat(deploy["ts"])


def fix_loop(
    record: IncidentRecord,
    decided_at: datetime,
    deploys: list[dict],
    carries_fix: Callable[[str], bool],
    others: list[IncidentRecord],
    now: datetime,
) -> dict:
    """carries_fix(version): does that release contain OpsPilot's test for this incident?"""
    keys = {t.problem.key for t in record.paging}
    result = {"checked_at": now.isoformat()}
    if not keys:
        return result | {"stage": FixLoopStage.NO_KEYS, "detail": "no paging failure to watch"}
    ordered = sorted(deploys, key=_at)
    fixed = next(
        (d for d in ordered if _at(d) >= decided_at and carries_fix(d["version"])),
        None,
    )
    if fixed is None:
        detail = "the pull request is not in a deployed release yet"
        return result | {"stage": FixLoopStage.WAITING, "detail": detail}

    at = _at(fixed)
    result |= {"fixed_version": fixed["version"], "deployed_at": at.isoformat()}
    running = ordered[-1]
    if not carries_fix(running["version"]):
        detail = f"{running['version']} is running now, without the fix"
        return result | {"stage": FixLoopStage.NOT_RUNNING, "detail": detail}

    later = sorted(
        o.id
        for o in others
        if o.id != record.id and o.first_seen > at and keys & {t.problem.key for t in o.problems}
    )
    if record.last_seen > at or later:
        where = ", ".join(later) if later else record.id
        detail = f"the same failure was seen after {fixed['version']} was deployed ({where})"
        return result | {"stage": FixLoopStage.CAME_BACK, "detail": detail, "incidents": later}
    quiet = now - at
    if quiet < VERIFY_AFTER:
        minutes = int(quiet.total_seconds() // 60)
        detail = f"quiet for {minutes} of {int(VERIFY_AFTER.total_seconds() // 60)} minutes"
        return result | {"stage": FixLoopStage.DEPLOYED, "detail": detail}
    minutes = int(quiet.total_seconds() // 60)
    detail = f"{fixed['version']} is running and the failure has stayed gone for {minutes} min"
    return result | {"stage": FixLoopStage.VERIFIED, "detail": detail}
