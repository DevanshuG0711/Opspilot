"""R7a deploy guard: did a deploy that just happened make things worse? Plain rules, no LLM.

Normal triage pages only on big failures (5+ server errors AND 5 %+ of an endpoint). A bad
deploy often starts smaller: 2-4 % of requests failing. Waiting for 5 % means more users hurt.
After a deploy we know WHEN things may have changed, so we can compare fairly:

    before = the 15 minutes before the deploy, after = from the deploy until now (max 30 min)

per endpoint of the deployed service and of the services that call it (users feel a payments
bug on orders). An endpoint is a regression when, after the deploy, it has enough traffic to
judge (MIN_REQUESTS, MIN_ERRORS) and its server-error rate rose clearly: by MIN_RISE points AND
to at least RISE_FACTOR x the old rate. Then its "watch" problem is promoted to "page", with the
deploy as evidence. Everything after that (incident, dedup, alert, investigation, gate, human
approval, rollback) is the normal path: the guard never acts by itself.

Only the NEWEST deploy of each service is judged: after a rollback the rollback is what counts.
"""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from app.domain.problems import (
    Decision,
    DeployRegression,
    EndpointHealth,
    ProblemKind,
    Triaged,
)
from app.tools.interfaces import DeployHistory, ProblemSource

BEFORE = timedelta(minutes=15)
GUARD_FOR = timedelta(minutes=30)  # deploys older than this are judged by normal triage only
MIN_AFTER = timedelta(minutes=3)  # rows reach App Insights late: judging sooner is noise
MIN_REQUESTS = 20  # requests to the endpoint after the deploy
MIN_ERRORS = 3  # server errors after the deploy (fewer is a blip)
MIN_RISE = 0.02  # the rate must rise by 2+ percentage points ...
RISE_FACTOR = 2.0  # ... and at least double


class GuardStatus(StrEnum):
    WAITING = "waiting"  # too early or too little traffic to judge
    OK = "ok"
    REGRESSED = "regressed"


def deployed_at(deploy: dict) -> datetime:
    at = datetime.fromisoformat(deploy["ts"])
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def newest_recent(deploys: Iterable[dict], now: datetime) -> dict | None:
    """The newest deploy, if it happened within GUARD_FOR (and not in the future)."""
    ordered = sorted(deploys, key=deployed_at)
    if not ordered:
        return None
    newest = ordered[-1]
    age = now - deployed_at(newest)
    return newest if timedelta(0) <= age <= GUARD_FOR else None


def regressions(
    deploy: dict,
    before: list[EndpointHealth],
    after: list[EndpointHealth],
    watched: set[str],
) -> list[DeployRegression]:
    old = {(h.service, h.endpoint): h for h in before}
    found = []
    for now in after:
        if now.service not in watched:
            continue
        if now.total < MIN_REQUESTS or now.server_errors < MIN_ERRORS:
            continue
        was = old.get((now.service, now.endpoint)) or EndpointHealth(
            service=now.service, endpoint=now.endpoint, total=0, server_errors=0
        )
        if now.rate - was.rate >= MIN_RISE and now.rate >= RISE_FACTOR * was.rate:
            found.append(
                DeployRegression(
                    service=deploy["service"],
                    version=deploy["version"],
                    previous_version=deploy.get("previous_version"),
                    deployed_at=deployed_at(deploy),
                    endpoint_service=now.service,
                    endpoint=now.endpoint,
                    before=was,
                    after=now,
                )
            )
    return found


def judge(
    deploy: dict,
    before: list[EndpointHealth],
    after: list[EndpointHealth],
    watched: set[str],
    now: datetime,
) -> dict:
    """One deploy's verdict: status, regressions (DeployRegression list) and a short detail."""
    base = {"service": deploy["service"], "version": deploy["version"], "regressions": []}
    age = now - deployed_at(deploy)
    minutes = int(age.total_seconds() // 60)
    if age < MIN_AFTER:
        return base | {"status": GuardStatus.WAITING, "detail": f"deployed {minutes} min ago"}
    found = regressions(deploy, before, after, watched)
    if found:
        worst = max(found, key=lambda r: r.after.rate)
        detail = (
            f"{worst.endpoint_service} {worst.endpoint}: 5xx {worst.before.rate:.1%} ->"
            f" {worst.after.rate:.1%} ({worst.after.server_errors} of {worst.after.total})"
        )
        return base | {"status": GuardStatus.REGRESSED, "regressions": found, "detail": detail}
    judged = [h for h in after if h.service in watched and h.total >= MIN_REQUESTS]
    if not judged:
        return base | {"status": GuardStatus.WAITING, "detail": "too little traffic to judge"}
    return base | {"status": GuardStatus.OK, "detail": f"{len(judged)} endpoints compared"}


def promote(triaged: list[Triaged], found: list[DeployRegression], now: datetime) -> list[Triaged]:
    """Page the failed-request problems the guard found; attach the deploy as evidence."""
    by_endpoint = {(r.endpoint_service, r.endpoint): r for r in found}
    out = []
    for t in triaged:
        reg = by_endpoint.get((t.problem.service, t.problem.signature))
        if reg is None or t.problem.kind != ProblemKind.FAILED_REQUESTS:
            out.append(t)
            continue
        minutes = int((now - reg.deployed_at).total_seconds() // 60)
        note = (
            f"deploy guard: {reg.service} {reg.version} deployed {minutes} min ago, then"
            f" {reg.endpoint} got 5xx {reg.before.rate:.1%} -> {reg.after.rate:.1%}"
            f" ({reg.after.server_errors} of {reg.after.total})"
        )
        reason = note if t.decision == Decision.WATCH else f"{t.reason}; {note}"
        out.append(Triaged(problem=t.problem, decision=Decision.PAGE, reason=reason, deploy=reg))
    return out


def guard(
    source: ProblemSource,
    history: DeployHistory,
    services: Iterable[str],
    calls: list[tuple[str, str]],
    triaged: list[Triaged],
    now: datetime,
) -> tuple[list[Triaged], list[dict]]:
    """Judge each service's newest recent deploy; return the (maybe promoted) problems and the
    verdicts (for the watch log)."""
    verdicts, found = [], []
    for service in sorted(services):
        deploy = newest_recent(history.deploys(service), now)
        if deploy is None:
            continue
        at = deployed_at(deploy)
        watched = {service} | {caller for caller, callee in calls if callee == service}
        before = source.endpoint_health(at - BEFORE, at)
        after = source.endpoint_health(at, min(now, at + GUARD_FOR))
        verdict = judge(deploy, before, after, watched, now)
        verdicts.append(verdict)
        found += verdict["regressions"]
    return promote(triaged, found, now), verdicts
