from datetime import UTC, datetime

from app.adapters.telemetry import appinsights_problems as detector
from app.adapters.telemetry.appinsights_problems import AppInsightsProblems
from app.domain.problems import Problem, ProblemKind

START = datetime(2026, 12, 11, 6, 0, tzinfo=UTC)
END = datetime(2026, 12, 11, 6, 30, tzinfo=UTC)
T1, T2 = "2026-12-11T06:05:00Z", "2026-12-11T06:20:00Z"
GATEWAY = "card gateway unreachable: connection refused (cards.gateway.example:{})"

ROWS = {  # shaped like what App Insights returned for payments_gateway_down
    "requests": [
        {
            "service": "orders-api",
            "operation": "POST /orders",
            "total": 40,
            "failed": 30,
            "server_errors": 30,
            "first_seen": T1,
            "last_seen": T2,
            "codes": '["502"]',  # KQL arrays arrive as JSON text
        }
    ],
    "exceptions": [
        {
            "service": "payments-api",
            "signature": "requests.exceptions.ConnectTimeout",
            "events": 1,
            "first_seen": T1,
            "last_seen": T1,
            "sample": None,
        }
    ],
    "traces": [
        {
            "service": "payments-api",
            "signature": GATEWAY.format("#"),
            "events": 30,
            "first_seen": T1,
            "last_seen": T2,
            "sample": GATEWAY.format("443"),
        },
        {
            "service": "orders-api",
            "signature": "payments call failed",
            "events": 30,
            "first_seen": T1,
            "last_seen": T2,
            "sample": "payments call failed",
        },
    ],
}


class FakeKql:
    """Answers by table name and remembers every query and window it was given."""

    def __init__(self, rows=None):
        self.rows = ROWS if rows is None else rows
        self.calls = []

    def __call__(self, query, start, end):
        self.calls.append((query, start, end))
        return self.rows.get(query.split()[0], [])


def test_finds_failures_from_all_three_signals_impact_first():
    problems = AppInsightsProblems(FakeKql()).find_problems(START, END)
    assert [(p.service, p.kind, p.count) for p in problems] == [
        ("orders-api", ProblemKind.FAILED_REQUESTS, 30),
        ("orders-api", ProblemKind.ERROR_LOGS, 30),
        ("payments-api", ProblemKind.EXCEPTIONS, 1),
        ("payments-api", ProblemKind.ERROR_LOGS, 30),
    ]


def test_failed_requests_keep_how_many_out_of_how_many_and_which_codes():
    orders = AppInsightsProblems(FakeKql()).find_problems(START, END)[0]
    assert (orders.signature, orders.count, orders.total) == ("POST /orders", 30, 40)
    assert orders.server_errors == 30
    assert orders.codes == ["502"]
    assert orders.first_seen == datetime(2026, 12, 11, 6, 5, tzinfo=UTC)


def test_codes_may_also_arrive_as_a_list_and_a_missing_sample_is_empty():
    rows = {**ROWS, "requests": [{**ROWS["requests"][0], "codes": ["504", "502"]}]}
    problems = AppInsightsProblems(FakeKql(rows)).find_problems(START, END)
    assert problems[0].codes == ["502", "504"]
    assert problems[2].sample == ""  # the exception row had no message


def test_queries_are_fixed_text_and_the_window_travels_separately():
    kql = FakeKql()
    AppInsightsProblems(kql).find_problems(START, END)
    queries = [q for q, _, _ in kql.calls]
    assert queries == [detector.FAILED_REQUESTS, detector.EXCEPTIONS, detector.ERROR_LOGS]
    assert all((s, e) == (START, END) for _, s, e in kql.calls)


def test_the_same_failure_in_another_window_has_the_same_key():
    first = Problem(
        service="payments-api",
        kind=ProblemKind.ERROR_LOGS,
        signature="database connection pool exhausted",
        count=3,
        first_seen=T1,
        last_seen=T1,
    )
    later = first.model_copy(update={"count": 40, "last_seen": T2})
    elsewhere = first.model_copy(update={"service": "orders-api"})
    assert first.key == later.key
    assert first.key != elsewhere.key


def test_nothing_failing_means_no_problems():
    assert AppInsightsProblems(FakeKql({})).find_problems(START, END) == []


def test_calls_come_back_as_caller_callee_pairs():
    kql = FakeKql(
        {"dependencies": [{"caller": "orders-api", "callee": "payments-api", "calls": 9}]}
    )
    assert AppInsightsProblems(kql).find_calls(START, END) == [("orders-api", "payments-api")]
    assert kql.calls == [(detector.CALLS, START, END)]
