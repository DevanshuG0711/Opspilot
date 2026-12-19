"""R6f: after the pull request: deployed? still running? did the same failure come back?"""

from datetime import UTC, datetime, timedelta

from app.domain.incidents import IncidentRecord, IncidentStatus
from app.domain.problems import Decision, Problem, ProblemKind, Triaged
from app.services.fix_loop import FixLoopStage, fix_loop

T0 = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
DECIDED = T0 + timedelta(minutes=20)
FIXED = {"v1.4.3", "v1.4.4"}  # releases that contain OpsPilot's test


def problem(signature="POST /orders", decision=Decision.PAGE, at=T0):
    p = Problem(
        service="payments-api",
        kind=ProblemKind.FAILED_REQUESTS,
        signature=signature,
        count=40,
        first_seen=at,
        last_seen=at,
    )
    return Triaged(problem=p, decision=decision, reason="test")


def incident(id_, problems, first=T0, last=T0):
    return IncidentRecord(
        services=["payments-api"],
        problems=problems,
        first_seen=first,
        last_seen=last,
        id=id_,
        status=IncidentStatus.RESOLVED,
        opened_at=first,
    )


def deploy(version, minutes):
    return {"ts": (T0 + timedelta(minutes=minutes)).isoformat(), "version": version}


HISTORY = [deploy("v1.4.1", -600), deploy("v1.4.2", -5), deploy("v1.4.1", 10)]  # + rollback
THIS = incident("inc-a", [problem()], last=T0 + timedelta(minutes=8))


def check(deploys, others=(), now_minutes=200, record=THIS):
    now = T0 + timedelta(minutes=now_minutes)
    return fix_loop(record, DECIDED, deploys, lambda v: v in FIXED, list(others), now)


def test_waits_until_a_release_with_the_test_is_deployed():
    assert check(HISTORY)["stage"] == FixLoopStage.WAITING


def test_a_release_deployed_before_the_decision_cannot_carry_the_fix():
    early = [*HISTORY[:2], deploy("v1.4.3", 15)]  # before DECIDED: some other v1.4.3
    assert check(early)["stage"] == FixLoopStage.WAITING


def test_deployed_then_verified_after_thirty_quiet_minutes():
    deploys = [*HISTORY, deploy("v1.4.3", 60)]
    soon = check(deploys, now_minutes=75)
    assert soon["stage"] == FixLoopStage.DEPLOYED and soon["fixed_version"] == "v1.4.3"
    assert "15 of 30" in soon["detail"]
    later = check(deploys, now_minutes=91)
    assert later["stage"] == FixLoopStage.VERIFIED


def test_a_later_release_that_still_has_the_fix_keeps_it_verified():
    deploys = [*HISTORY, deploy("v1.4.3", 60), deploy("v1.4.4", 70)]
    result = check(deploys)
    assert result["stage"] == FixLoopStage.VERIFIED and result["fixed_version"] == "v1.4.3"


def test_rolled_back_to_a_release_without_the_fix():
    deploys = [*HISTORY, deploy("v1.4.3", 60), deploy("v1.4.2", 70)]
    result = check(deploys)
    assert result["stage"] == FixLoopStage.NOT_RUNNING and "v1.4.2" in result["detail"]


def test_the_same_failure_in_a_later_incident_means_it_came_back():
    deploys = [*HISTORY, deploy("v1.4.3", 60)]
    after = T0 + timedelta(minutes=120)
    comeback = incident("inc-b", [problem(at=after)], first=after, last=after)
    result = check(deploys, others=[THIS, comeback])
    assert result["stage"] == FixLoopStage.CAME_BACK and result["incidents"] == ["inc-b"]


def test_a_different_failure_later_is_not_a_comeback():
    deploys = [*HISTORY, deploy("v1.4.3", 60)]
    after = T0 + timedelta(minutes=120)
    other = incident("inc-c", [problem("GET /auth/callback", at=after)], first=after, last=after)
    before = incident("inc-d", [problem()], first=T0 - timedelta(days=1))  # older: not after
    assert check(deploys, others=[other, before])["stage"] == FixLoopStage.VERIFIED


def test_still_failing_after_the_fix_was_deployed_means_it_came_back():
    deploys = [*HISTORY, deploy("v1.4.3", 60)]
    still = incident("inc-a", [problem()], last=T0 + timedelta(minutes=65))
    result = check(deploys, record=still)
    assert result["stage"] == FixLoopStage.CAME_BACK and "inc-a" in result["detail"]


def test_an_incident_without_paging_failures_has_nothing_to_watch():
    quiet = incident("inc-e", [problem(decision=Decision.WATCH)])
    assert check(HISTORY, record=quiet)["stage"] == FixLoopStage.NO_KEYS
