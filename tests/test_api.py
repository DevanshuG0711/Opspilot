from datetime import UTC, datetime
from typing import TypedDict

import jwt
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.api.app import ApiDeps, create_app
from app.api.auth import hash_password
from app.api.ratelimit import RateLimiter
from app.domain.incidents import IncidentRecord
from app.domain.problems import Decision, Problem, ProblemKind, Triaged
from app.domain.users import Role, User
from app.persistence.incidents import InMemoryIncidentStore
from app.persistence.investigations import read_investigation
from app.persistence.jobs import InMemoryJobQueue
from app.persistence.users import InMemoryUserStore

SECRET = "test-secret-" + "x" * 30
T0 = datetime(2026, 12, 14, 6, 0, tzinfo=UTC)
PASSWORD = "correct horse battery"
WAITING = {
    "waiting_for_approval": True,
    "request": {"kind": "ops_action", "action": {"type": "rollback"}},
    "answer": "...",
    "report": None,
    "decision": None,
    "approval": None,
    "execution": None,
}


def record(incident_id, thread_id=None):
    problem = Problem(
        service="orders-api",
        kind=ProblemKind.FAILED_REQUESTS,
        signature="<script>alert(1)</script>",  # hostile text must travel as plain data
        count=30,
        first_seen=T0,
        last_seen=T0,
    )
    triaged = Triaged(problem=problem, decision=Decision.PAGE, reason="users felt it")
    return IncidentRecord(
        services=["orders-api"],
        problems=[triaged],
        first_seen=T0,
        last_seen=T0,
        id=incident_id,
        opened_at=T0,
        thread_id=thread_id,
    )


@pytest.fixture
def setup():
    incidents = InMemoryIncidentStore()
    incidents.save(record("inc-waiting", "inc-waiting"))
    incidents.save(record("inc-new"))
    users = InMemoryUserStore(
        [
            User(username="alice", role=Role.APPROVER, password_hash=hash_password(PASSWORD)),
            User(username="victor", role=Role.VIEWER, password_hash=hash_password(PASSWORD)),
        ]
    )
    jobs = InMemoryJobQueue()
    states = {"inc-waiting": WAITING}
    deps = ApiDeps(incidents, users, jobs, states.get, SECRET, login_limit=RateLimiter(5, 60))
    return TestClient(create_app(deps)), jobs


def sign_in(client, username):
    response = client.post("/api/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_page_and_health_carry_security_headers(setup):
    client, _ = setup
    page = client.get("/")
    assert page.status_code == 200 and "OpsPilot" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"
    assert client.get("/health").json() == {"status": "ok"}


def test_login_errors_do_not_say_which_part_was_wrong(setup):
    client, _ = setup
    wrong = client.post("/api/login", json={"username": "alice", "password": "nope"})
    unknown = client.post("/api/login", json={"username": "mallory", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_too_many_sign_in_attempts_are_slowed_down(setup):
    client, _ = setup
    codes = [
        client.post("/api/login", json={"username": "alice", "password": "guess"}).status_code
        for _ in range(6)
    ]
    assert codes == [401] * 5 + [429]


def proxied(behind_proxy):
    users = InMemoryUserStore(
        [User(username="alice", role=Role.APPROVER, password_hash=hash_password(PASSWORD))]
    )
    deps = ApiDeps(
        InMemoryIncidentStore(),
        users,
        InMemoryJobQueue(),
        lambda _t: None,
        SECRET,
        behind_proxy=behind_proxy,
    )
    return TestClient(create_app(deps))


def guess(client, forwarded):
    body = {"username": "alice", "password": "wrong guess"}
    return client.post("/api/login", json=body, headers={"X-Forwarded-For": forwarded}).status_code


def test_behind_the_proxy_only_the_last_forwarded_ip_counts():
    client = proxied(behind_proxy=True)
    # the attacker rotates the fake first entry; the proxy-written last entry stays the same
    codes = [guess(client, f"10.0.0.{i}, 203.0.113.7") for i in range(6)]
    assert codes == [401] * 5 + [429]
    assert guess(client, "198.51.100.9") == 401  # a different real caller is not blocked


def test_one_name_is_limited_from_any_number_of_ips():
    client = proxied(behind_proxy=True)
    codes = [guess(client, f"203.0.113.{i}") for i in range(11)]
    assert codes == [401] * 10 + [429]


def test_without_a_proxy_the_header_is_ignored():
    client = proxied(behind_proxy=False)
    codes = [guess(client, f"203.0.113.{i}") for i in range(6)]
    assert codes == [401] * 5 + [429]  # all from the same real connection


def test_everything_except_login_needs_a_valid_token(setup):
    client, _ = setup
    assert client.get("/api/incidents").status_code == 401
    forged = jwt.encode({"sub": "alice", "role": "approver", "exp": 9999999999}, "x" * 40)
    headers = {"Authorization": f"Bearer {forged}"}
    assert client.get("/api/incidents", headers=headers).status_code == 401


def test_viewer_reads_but_cannot_decide(setup):
    client, jobs = setup
    viewer = sign_in(client, "victor")
    listed = client.get("/api/incidents", headers=viewer).json()
    assert {i["id"]: i["stage"] for i in listed} == {
        "inc-waiting": "waiting for a decision",
        "inc-new": "not investigated",
    }
    detail = client.get("/api/incidents/inc-waiting", headers=viewer).json()
    assert detail["decisions"] == []  # no buttons for a viewer
    assert detail["problems"][0]["signature"] == "<script>alert(1)</script>"  # data, as is
    decide = client.post(
        "/api/incidents/inc-waiting/decision", json={"decision": "approve"}, headers=viewer
    )
    assert decide.status_code == 403
    assert jobs.jobs == []


def test_approver_decision_is_signed_by_the_token_and_queued_once(setup):
    client, jobs = setup
    alice = sign_in(client, "alice")
    assert client.get("/api/incidents/inc-waiting", headers=alice).json()["decisions"] == [
        "approve",
        "reject",
    ]
    body = {"decision": "approve", "comment": "go", "by": "someone-else"}
    first = client.post("/api/incidents/inc-waiting/decision", json=body, headers=alice)
    assert first.status_code == 202
    [job] = jobs.jobs
    assert job["kind"] == "resume"
    assert job["payload"]["answer"] == {
        "approved": True,
        "by": "alice",  # from the token: the "by" in the body is ignored
        "comment": "go",
        "decision": "approve",
    }
    again = client.post(
        "/api/incidents/inc-waiting/decision", json={"decision": "reject"}, headers=alice
    )
    assert again.status_code == 409  # the first decision wins


def test_decisions_must_fit_the_request(setup):
    client, _ = setup
    alice = sign_in(client, "alice")
    odd = client.post(
        "/api/incidents/inc-waiting/decision", json={"decision": "accept"}, headers=alice
    )
    assert odd.status_code == 422  # "accept" is for code fixes (R6), not ops actions
    idle = client.post(
        "/api/incidents/inc-new/decision", json={"decision": "approve"}, headers=alice
    )
    assert idle.status_code == 409
    missing = client.get("/api/incidents/inc-nope", headers=alice)
    assert missing.status_code == 404


class S(TypedDict, total=False):
    report: dict
    approval: dict


def test_reader_sees_a_paused_graph_and_its_request():
    graph = StateGraph(S)
    graph.add_node("finalize", lambda s: {"report": {"root_cause_service": "payments-api"}})
    graph.add_node(
        "human_approval",
        lambda s: {"approval": interrupt({"kind": "ops_action", "answer": "long"})},
    )
    graph.add_edge(START, "finalize")
    graph.add_edge("finalize", "human_approval")
    graph.add_edge("human_approval", END)
    saver = InMemorySaver()
    graph.compile(checkpointer=saver).invoke({}, {"configurable": {"thread_id": "t1"}})
    state = read_investigation(saver, "t1")
    assert state["waiting_for_approval"] is True
    assert state["request"] == {"kind": "ops_action"}  # the long answer is reported separately
    assert state["report"] == {"root_cause_service": "payments-api"}
    assert read_investigation(saver, "missing") is None
