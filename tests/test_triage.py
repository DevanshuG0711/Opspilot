from app.domain.problems import Decision, Problem, ProblemKind
from app.services.triage import triage, triage_problem

T = "2026-12-11T06:05:00Z"


def requests_problem(server_errors, total, count=None, codes=("503",)):
    return Problem(
        service="payments-api",
        kind=ProblemKind.FAILED_REQUESTS,
        signature="POST /charge",
        count=server_errors if count is None else count,
        total=total,
        server_errors=server_errors,
        codes=list(codes),
        first_seen=T,
        last_seen=T,
    )


def other_problem(kind, signature):
    return Problem(
        service="orders-api", kind=kind, signature=signature, count=9, first_seen=T, last_seen=T
    )


def test_server_errors_users_felt_page():
    result = triage_problem(requests_problem(server_errors=60, total=60))
    assert result.decision == Decision.PAGE
    assert "60 of 60 requests to POST /charge got a server error (100%)" in result.reason


def test_exceptions_and_error_logs_alone_are_watched():
    imds = other_problem(ProblemKind.EXCEPTIONS, "requests.exceptions.ConnectTimeout")
    log = other_problem(ProblemKind.ERROR_LOGS, "payments call failed")
    assert [t.decision for t in triage([imds, log])] == [Decision.WATCH, Decision.WATCH]


def test_client_errors_only_are_watched():
    result = triage_problem(requests_problem(server_errors=0, total=50, count=30, codes=["400"]))
    assert result.decision == Decision.WATCH
    assert "client errors only (400)" in result.reason


def test_a_blip_is_watched_by_count_and_by_rate():
    few = triage_problem(requests_problem(server_errors=4, total=10))  # 40 % but only 4
    rare = triage_problem(requests_problem(server_errors=40, total=1000))  # 40 but only 4 %
    assert (few.decision, rare.decision) == (Decision.WATCH, Decision.WATCH)
    assert "too small to page" in few.reason


def test_exactly_at_both_thresholds_pages():
    assert triage_problem(requests_problem(server_errors=5, total=100)).decision == Decision.PAGE


def test_only_the_5xx_part_of_mixed_failures_counts():
    # 40 failed, but 36 were 400s (callers' mistakes) and only 4 were 503s: not enough to page
    mixed = requests_problem(server_errors=4, total=100, count=40, codes=["400", "503"])
    assert triage_problem(mixed).decision == Decision.WATCH
