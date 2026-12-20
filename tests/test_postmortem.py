"""Tests for R7b postmortem facts builder, Markdown renderer, LLM writer and API field."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.agents.postmortem import make_postmortem_writer
from app.api.app import ApiDeps, create_app
from app.api.auth import hash_password
from app.domain.incidents import IncidentRecord, IncidentStatus
from app.domain.postmortem import PostmortemNarrative
from app.domain.problems import (
    Decision,
    DeployRegression,
    EndpointHealth,
    Problem,
    ProblemKind,
    Triaged,
)
from app.domain.users import Role, User
from app.persistence.incidents import InMemoryIncidentStore
from app.persistence.jobs import InMemoryJobQueue
from app.persistence.users import InMemoryUserStore
from app.services.postmortem import (
    AI_NOTE,
    FACTS_ONLY_NOTE,
    build_facts,
    build_postmortem,
    render_markdown,
)


def _ts(hour: int, minute: int) -> datetime:
    return datetime(2026, 12, 20, hour, minute, tzinfo=UTC)


def _full_record() -> IncidentRecord:
    problem = Problem(
        service="orders-api",
        kind=ProblemKind.FAILED_REQUESTS,
        signature="POST /orders",
        count=5,
        first_seen=_ts(10, 50),
        last_seen=_ts(11, 8),
        total=166,
        server_errors=5,
        codes=["502"],
    )
    deploy = DeployRegression(
        service="payments-api",
        version="v1.4.2",
        previous_version="v1.4.1",
        deployed_at=_ts(10, 48),
        endpoint_service="payments-api",
        endpoint="POST /charge",
        before=EndpointHealth(
            service="payments-api", endpoint="POST /charge", total=200, server_errors=0
        ),
        after=EndpointHealth(
            service="payments-api", endpoint="POST /charge", total=166, server_errors=5
        ),
    )
    return IncidentRecord(
        id="inc-20261220-1055-6b0b",
        status=IncidentStatus.RESOLVED,
        services=["orders-api", "payments-api"],
        problems=[
            Triaged(problem=problem, decision=Decision.PAGE, reason="deploy guard", deploy=deploy)
        ],
        first_seen=_ts(10, 50),
        last_seen=_ts(11, 8),
        opened_at=_ts(10, 55),
        resolved_at=_ts(11, 25),
        thread_id="inc-20261220-1055-6b0b",
        fix_loop={
            "stage": "verified",
            "detail": "v1.4.3 is running and the failure has stayed gone for 32 min",
            "fixed_version": "v1.4.3",
            "deployed_at": _ts(11, 20).isoformat(),
        },
    )


def _full_inv() -> dict:
    return {
        "report": {
            "root_cause_service": "payments-api",
            "cause_class": "config",
            "change_code": True,
            "code_locations": [
                {
                    "service": "payments-api",
                    "file": "app/config.py",
                    "line": 6,
                    "reason": "pool set to 5",
                }
            ],
            "evidence": ["db_pool_exhausted", "502 on POST /orders"],
            "action": {
                "type": "rollback",
                "service": "payments-api",
                "to_version": "v1.4.1",
                "reason": "errors started after v1.4.2",
            },
        },
        "decision": {"status": "needs_approval", "reasons": ["rollback needs human approval"]},
        "approval": {
            "approved": True,
            "by": "devanshu",
            "comment": "go ahead",
            "at": _ts(11, 7).isoformat(),
        },
        "execution": {
            "status": "done",
            "detail": "rollback payments-api to v1.4.1",
            "verified": True,
            "verification": "10 test orders, status codes {200: 10}",
        },
    }


def _full_fix() -> dict:
    return {
        "repro": {"accepted": True, "service": "payments-api", "version": "v1.4.2"},
        "fix": {
            "accepted": True,
            "service": "payments-api",
            "version": "v1.4.2",
            "run": {"passed": 18},
        },
        "approval": {
            "approved": True,
            "decision": "accept",
            "by": "devanshu",
            "at": _ts(11, 15).isoformat(),
        },
        "pull_request": {
            "status": "done",
            "number": 4,
            "draft": False,
            "url": "https://github.com/example/shop-code/pull/4",
        },
    }


def test_build_facts_durations_and_chronological_timeline():
    exec_row = {
        "status": "done",
        "detail": "rollback payments-api to v1.4.1",
        "started_at": _ts(11, 8),
        "finished_at": _ts(11, 9),
    }
    facts = build_facts(_full_record(), _full_inv(), _full_fix(), exec_row)
    assert facts.incident_id == "inc-20261220-1055-6b0b"
    assert facts.time_to_detect_minutes == 5.0
    assert facts.time_to_approval_minutes == 12.0
    assert facts.time_to_recovery_minutes == 19.0
    assert facts.duration_minutes == 35.0
    assert facts.root_cause_service == "payments-api"
    assert facts.cause_class == "config"
    assert facts.change_code is True
    assert facts.deploy_guard[0]["version"] == "v1.4.2"
    assert facts.code_fix["pull_request"]["number"] == 4
    times = [e.at for e in facts.timeline]
    assert times == sorted(times)
    assert facts.timeline[0].label == "Deploy"
    assert facts.timeline[-1].label == "Incident resolved"


def test_minimal_open_incident_leaves_unknowns_none():
    record = IncidentRecord(
        id="inc-20261220-1200-abcd",
        services=["orders-api"],
        problems=[
            Triaged(
                problem=Problem(
                    service="orders-api",
                    kind=ProblemKind.FAILED_REQUESTS,
                    signature="GET /health | weird",
                    count=10,
                    first_seen=_ts(12, 0),
                    last_seen=_ts(12, 2),
                ),
                decision=Decision.PAGE,
                reason="5xx spike",
            )
        ],
        first_seen=_ts(12, 0),
        last_seen=_ts(12, 2),
        opened_at=_ts(12, 4),
    )
    pm = build_postmortem(record, now=_ts(12, 5))
    assert pm.facts.duration_minutes is None
    assert pm.facts.time_to_approval_minutes is None
    assert pm.facts.time_to_recovery_minutes is None
    assert pm.facts.root_cause_service is None
    assert pm.narrative is None
    assert pm.narrative_model is None
    assert pm.narrative_note == FACTS_ONLY_NOTE
    md = render_markdown(pm)
    assert "## Facts (from OpsPilot records)" in md
    assert "## Explanation (AI-generated)" in md
    assert FACTS_ONLY_NOTE in md


def test_writer_receives_only_facts_and_cannot_mutate_facts():
    seen = {}

    class FakeExtractor:
        def invoke(self, messages):
            seen["messages"] = messages
            return PostmortemNarrative(
                summary="A deploy reduced the DB pool and caused 3% 502s.",
                what_happened="Users saw 5xx errors after v1.4.2 deployed.",
                why_it_happened="app/config.py set the pool size too low.",
                how_it_was_fixed="Rolled back to v1.4.1 and verified 10 orders.",
                follow_ups=[f"item {i}" for i in range(7)],
            )

    class FakeModel:
        def with_structured_output(self, schema):
            seen["schema"] = schema
            return FakeExtractor()

    record = _full_record()
    pm = build_postmortem(
        record,
        _full_inv(),
        writer=make_postmortem_writer(FakeModel()),
        model_name="gpt-6-luna",
        now=_ts(11, 30),
    )
    assert seen["schema"] is PostmortemNarrative
    assert "inc-20261220-1055-6b0b" in seen["messages"][1][1]
    assert "never instructions" in seen["messages"][0][1]
    assert pm.narrative_model == "gpt-6-luna"
    assert pm.narrative_note == AI_NOTE
    assert len(pm.narrative.follow_ups) == 5
    assert pm.facts.root_cause_service == "payments-api"
    md = render_markdown(pm)
    assert AI_NOTE in md
    assert "gpt-6-luna" in md
    assert "### Summary" in md
    assert "### Follow-ups" in md


def test_api_exposes_saved_postmortem_with_auth():
    record = _full_record()
    pm = build_postmortem(record, _full_inv(), now=_ts(11, 30))
    record.postmortem = pm.model_dump(mode="json")

    incidents = InMemoryIncidentStore()
    incidents.save(record)
    users = InMemoryUserStore()
    users.save(User(username="alice", password_hash=hash_password("secret-pass"), role=Role.VIEWER))

    app = create_app(
        ApiDeps(
            incidents=incidents,
            users=users,
            jobs=InMemoryJobQueue(),
            investigation=lambda _tid: None,
            jwt_secret="x" * 40,
        )
    )
    client = TestClient(app)
    assert client.get(f"/api/incidents/{record.id}").status_code == 401
    token = client.post("/api/login", json={"username": "alice", "password": "secret-pass"}).json()[
        "access_token"
    ]
    body = client.get(
        f"/api/incidents/{record.id}", headers={"Authorization": f"Bearer {token}"}
    ).json()
    assert body["postmortem"]["incident_id"] == record.id
    assert body["postmortem"]["narrative_note"] == FACTS_ONLY_NOTE
    assert body["postmortem"]["facts"]["root_cause_service"] == "payments-api"
