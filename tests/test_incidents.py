from app.domain.problems import Decision, Problem, ProblemKind, Triaged
from app.services.incidents import group_incidents

T1, T2 = "2026-12-14T06:05:00Z", "2026-12-14T06:20:00Z"
CALLS = [("orders-api", "payments-api")]


def item(service, decision, kind=ProblemKind.ERROR_LOGS, signature="x", seen=(T1, T1)):
    problem = Problem(
        service=service,
        kind=kind,
        signature=signature,
        count=30,
        first_seen=seen[0],
        last_seen=seen[1],
    )
    return Triaged(problem=problem, decision=decision, reason="r")


PAGE, WATCH = Decision.PAGE, Decision.WATCH


def test_services_that_call_each_other_make_one_incident_paging_first():
    gateway = item("payments-api", WATCH, signature="card gateway unreachable")
    orders = item("orders-api", PAGE, ProblemKind.FAILED_REQUESTS, "POST /orders", (T1, T2))
    charge = item("payments-api", PAGE, ProblemKind.FAILED_REQUESTS, "POST /charge")
    [incident] = group_incidents([gateway, orders, charge], CALLS)
    assert incident.services == ["orders-api", "payments-api"]
    assert [t.problem.signature for t in incident.problems] == [
        "POST /orders",
        "POST /charge",
        "card gateway unreachable",  # watched: rides along as evidence
    ]
    assert len(incident.paging) == 2
    assert (incident.first_seen.minute, incident.last_seen.minute) == (5, 20)


def test_without_a_call_between_them_two_failures_are_two_incidents():
    incidents = group_incidents([item("orders-api", PAGE), item("payments-api", PAGE)], [])
    assert [i.services for i in incidents] == [["orders-api"], ["payments-api"]]


def test_watch_only_problems_make_no_incident():
    imds = item("payments-api", WATCH, ProblemKind.EXCEPTIONS, "ConnectTimeout")
    assert group_incidents([imds, item("orders-api", WATCH)], CALLS) == []


def test_a_healthy_service_in_between_does_not_join_two_stories():
    calls = [("web", "orders-api"), ("orders-api", "payments-api")]  # orders is healthy now
    incidents = group_incidents([item("web", PAGE), item("payments-api", PAGE)], calls)
    assert len(incidents) == 2


def test_a_merely_noisy_neighbour_does_not_join_the_incident():
    # live triage check: payments only had start-up noise while orders' sign-ins failed
    signin = item("orders-api", PAGE, ProblemKind.FAILED_REQUESTS, "GET /auth/callback")
    noise = item(
        "payments-api", WATCH, ProblemKind.EXCEPTIONS, "requests.exceptions.ConnectionError"
    )
    [incident] = group_incidents([signin, noise], CALLS)
    assert incident.services == ["orders-api"]
    assert [t.problem.signature for t in incident.problems] == ["GET /auth/callback"]


def test_nothing_failing_means_no_incidents():
    assert group_incidents([], CALLS) == []
