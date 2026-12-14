from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from app.domain.incidents import Incident, IncidentRecord, IncidentStatus
from app.domain.problems import Decision, Problem, ProblemKind, Triaged
from app.persistence.db import single
from app.persistence.incidents import InMemoryIncidentStore, PostgresIncidentStore
from app.services.incidents import QUIET, track

T0 = datetime(2026, 12, 14, 6, 0, tzinfo=UTC)
LOCAL_DB = "postgresql://opspilot:opspilot@127.0.0.1:5432/opspilot"  # compose.yaml


def incident(*services, last_seen=T0, signature="POST /orders", first_seen=T0):
    problems = [
        Triaged(
            problem=Problem(
                service=s,
                kind=ProblemKind.FAILED_REQUESTS,
                signature=signature,
                count=30,
                first_seen=first_seen,
                last_seen=last_seen,
            ),
            decision=Decision.PAGE,
            reason="users felt it",
        )
        for s in services
    ]
    return Incident(
        services=sorted(services), problems=problems, first_seen=first_seen, last_seen=last_seen
    )


def test_a_new_failure_opens_one_incident():
    store = InMemoryIncidentStore()
    result = track(store, [incident("orders-api", "payments-api")], T0)
    [record] = result.new
    assert record.id.startswith("inc-20261214-0600-")
    assert store.open_incidents() == [record]
    assert (result.updated, result.resolved) == ([], [])


def test_the_same_failure_next_cycle_updates_it_and_opens_nothing_new():
    store = InMemoryIncidentStore()
    [first] = track(store, [incident("orders-api", "payments-api")], T0).new
    later = T0 + timedelta(minutes=5)
    result = track(store, [incident("orders-api", "payments-api", last_seen=later)], later)
    assert result.new == []  # no second investigation, no second email
    [updated] = result.updated
    assert updated.id == first.id
    assert (updated.first_seen, updated.last_seen) == (T0, later)


def test_a_known_service_joining_merges_into_the_open_incident():
    store = InMemoryIncidentStore()
    track(store, [incident("orders-api")], T0)
    result = track(store, [incident("orders-api", "payments-api")], T0 + timedelta(minutes=5))
    assert result.new == []
    assert result.updated[0].services == ["orders-api", "payments-api"]


def test_quiet_for_15_minutes_resolves_and_a_comeback_is_a_new_incident():
    store = InMemoryIncidentStore()
    [first] = track(store, [incident("orders-api")], T0).new
    assert track(store, [], T0 + QUIET - timedelta(minutes=1)).resolved == []  # not yet
    [resolved] = track(store, [], T0 + QUIET).resolved
    assert (resolved.id, resolved.status) == (first.id, IncidentStatus.RESOLVED)
    assert store.open_incidents() == []
    back = T0 + timedelta(hours=1)
    [again] = track(store, [incident("orders-api", last_seen=back)], back).new
    assert again.id != first.id


def test_a_comeback_after_a_quiet_gap_is_new_even_if_no_cycle_ran_in_between():
    # the watcher was stopped while the old incident went quiet, so no cycle resolved it
    store = InMemoryIncidentStore()
    [first] = track(store, [incident("orders-api")], T0).new
    back = T0 + timedelta(hours=2)
    result = track(store, [incident("orders-api", first_seen=back, last_seen=back)], back)
    [again] = result.new
    assert again.id != first.id  # its own incident: own investigation, own email
    [resolved] = result.resolved
    assert resolved.id == first.id


def test_unrelated_failures_are_separate_incidents():
    store = InMemoryIncidentStore()
    result = track(store, [incident("orders-api"), incident("payments-api")], T0)
    assert len(result.new) == 2


@pytest.fixture
def pg():
    """A real Postgres (docker compose up -d --wait); everything is rolled back at the end."""
    try:
        conn = psycopg.connect(LOCAL_DB, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("local Postgres is not running (docker compose up -d --wait)")
    with conn, conn.transaction(force_rollback=True):
        yield conn


def test_postgres_store_saves_finds_and_updates(pg):
    store = PostgresIncidentStore(single(pg))
    record = IncidentRecord(**incident("orders-api").model_dump(), id="inc-test-1", opened_at=T0)
    store.save(record)
    assert store.get("inc-test-1") == record
    assert record in store.open_incidents()

    store.save(record.model_copy(update={"status": IncidentStatus.RESOLVED, "resolved_at": T0}))
    assert store.get("inc-test-1").status == IncidentStatus.RESOLVED
    assert record.id not in {r.id for r in store.open_incidents()}
    assert store.get("inc-missing") is None
    assert store.recent(1)[0].id == "inc-test-1"
