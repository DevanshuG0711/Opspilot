from datetime import UTC, datetime, timedelta

import pytest

from app.adapters.executor.container_apps import ContainerAppsExecutor, revisions_to_deploys
from app.agents.safety_gate import check_rollback
from app.domain.actions import ActionType, ProposedAction
from app.persistence.executions import InMemoryExecutionLedger

T0 = datetime(2026, 12, 15, 17, 0, tzinfo=UTC)
KNOWN = {"payments-api", "orders-api"}


def rev(name, minutes, version, summary=None, by=None):
    return {
        "name": name,
        "created": T0 + timedelta(minutes=minutes),
        "version": version,
        "summary": summary,
        "deployed_by": by,
    }


# what payments-api looked like after yesterday's test: first deploy, a scale change (same
# version), the bad deploy, the manual fix, then the bad version again
HISTORY = [
    rev("pay--a", 0, "v1.4.1"),
    rev("pay--b", 5, "v1.4.1"),  # min replicas 0 -> 1: not a deploy
    rev("pay--c", 10, "v1.4.2", "Reduce DB connection pool size from 20 to 5", "ravi"),
    rev("pay--d", 20, "v1.4.1"),
    rev("pay--e", 30, "v1.4.2", "Reduce DB connection pool size from 20 to 5", "ravi"),
]


class FakePlatform:
    def __init__(self, revisions=HISTORY, statuses=(200,) * 10, fail=False):
        self.revs = list(revisions)
        self.statuses = list(statuses)
        self.fail = fail
        self.ops = []

    def revisions(self, service):
        return list(reversed(self.revs))  # Azure gives no promised order

    def redeploy(self, service, revision, note):
        self.ops.append(("redeploy", service, revision, note))
        if self.fail:
            raise RuntimeError("ARM said no")

    def restart(self, service):
        self.ops.append(("restart", service))

    def wait_ready(self, service):
        self.ops.append(("wait_ready", service))

    def probe(self):
        self.ops.append(("probe",))
        return self.statuses


def action(kind, service="payments-api", to_version=None):
    return {"type": kind, "service": service, "to_version": to_version, "reason": "x"}


@pytest.fixture
def ledger():
    return InMemoryExecutionLedger()


def test_revisions_become_deploys_and_same_version_revisions_are_skipped():
    deploys = revisions_to_deploys("payments-api", HISTORY)
    assert [(d["previous_version"], d["version"]) for d in deploys] == [
        (None, "v1.4.1"),
        ("v1.4.1", "v1.4.2"),
        ("v1.4.2", "v1.4.1"),
        ("v1.4.1", "v1.4.2"),
    ]
    assert deploys[-1]["summary"] == "Reduce DB connection pool size from 20 to 5"
    assert deploys[-1]["deployed_by"] == "ravi"
    assert deploys[0]["deployed_by"] == "unknown"  # nobody wrote a note on that revision
    assert deploys[0]["summary"] == "revision pay--a"


def test_the_safety_gate_reads_revision_history_like_the_file():
    deploys = revisions_to_deploys("payments-api", HISTORY)
    one_back = ProposedAction(
        type=ActionType.ROLLBACK, service="payments-api", to_version="v1.4.1", reason="x"
    )
    two_back = one_back.model_copy(update={"to_version": "v1.4.0"})
    assert check_rollback(one_back, deploys) == []
    assert check_rollback(two_back, deploys)  # blocked: not the version it replaced


def test_rollback_copies_the_newest_earlier_revision_that_ran_that_version(ledger):
    platform = FakePlatform()
    result = ContainerAppsExecutor(platform, ledger, KNOWN).execute(
        action("rollback", to_version="v1.4.1"), "inc-1"
    )
    assert result["status"] == "done"
    assert "revision pay--d" in result["detail"]  # the fix, not the very first revision
    kind, service, revision, note = platform.ops[0]
    assert (kind, service, revision) == ("redeploy", "payments-api", "pay--d")
    assert "inc-1" in note  # the deploy history will show who rolled back and why


def test_the_running_revision_is_never_a_rollback_target(ledger):
    platform = FakePlatform(revisions=[rev("pay--a", 0, "v1.4.1"), rev("pay--b", 5, "v1.4.2")])
    result = ContainerAppsExecutor(platform, ledger, KNOWN).execute(
        action("rollback", to_version="v1.4.2"), "inc-1"
    )
    assert result["status"] == "failed"
    assert platform.ops == [] and ledger.rows == {}  # nothing claimed, nothing done


def test_at_most_once_per_key(ledger):
    platform = FakePlatform()
    executor = ContainerAppsExecutor(platform, ledger, KNOWN)
    first = executor.execute(action("restart"), "inc-1")
    again = executor.execute(action("restart"), "inc-1")
    assert first["status"] == "done"
    assert again["status"] == "already_attempted"
    assert platform.ops == [("restart", "payments-api")]


def test_a_failed_action_is_recorded_and_never_retried(ledger):
    platform = FakePlatform(fail=True)
    executor = ContainerAppsExecutor(platform, ledger, KNOWN)
    result = executor.execute(action("rollback", to_version="v1.4.1"), "inc-1")
    assert result["status"] == "failed" and "ARM said no" in result["detail"]
    assert ledger.rows["inc-1"]["status"] == "failed"
    assert executor.execute(action("rollback", to_version="v1.4.1"), "inc-1")["status"] == (
        "already_attempted"  # claimed before acting: a crash halfway cannot cause a second try
    )
    assert len(platform.ops) == 1


@pytest.mark.parametrize(
    "bad",
    [
        action("free_disk_space"),
        action("investigate_further"),
        action("restart", service="../etc"),
        action("restart", service="opspilot-api"),  # OpsPilot never acts on itself
        action("rollback"),  # no to_version
        action("rollback", to_version="v9.9.9"),  # no revision ever ran it
    ],
)
def test_refused_actions_touch_nothing(ledger, bad):
    platform = FakePlatform()
    result = ContainerAppsExecutor(platform, ledger, KNOWN).execute(bad, "inc-1")
    assert result["status"] == "failed"
    assert platform.ops == [] and ledger.rows == {}


def test_verify_waits_for_the_new_revision_then_sends_real_orders(ledger):
    platform = FakePlatform(statuses=[200] * 9 + [502])
    executor = ContainerAppsExecutor(platform, ledger, KNOWN)
    executor.execute(action("rollback", to_version="v1.4.1"), "inc-1")
    check = executor.verify()
    assert platform.ops[1:] == [("wait_ready", "payments-api"), ("probe",)]
    assert check["ok"] is False  # one failed order is enough to say "not fixed"
    assert check["detail"] == "10 test orders, status codes {200: 9, 502: 1}"


class FakeAzure:
    """Just enough of ContainerAppsAPIClient, returning the SDK's real model objects."""

    def __init__(self):
        from azure.mgmt.appcontainers import models

        container = {"name": "payments-api", "image": "acr/fake:abc"}
        self.app = models.ContainerApp(
            {
                "location": "UAE North",
                "properties": {
                    "latestRevisionName": "pay--e",
                    "latestReadyRevisionName": "pay--e",
                    "template": {
                        "revisionSuffix": "e",
                        "scale": {"minReplicas": 1, "maxReplicas": 1},  # today's scale
                        "containers": [{**container, "env": [{"name": "SERVICE_VERSION",
                                                              "value": "v1.4.2"}]}],
                    },
                },
            }
        )  # fmt: skip
        env = [
            {"name": "SERVICE_VERSION", "value": "v1.4.1"},
            {"name": "FAULT_MODE", "value": "none"},
            {"name": "APPLICATIONINSIGHTS_CONNECTION_STRING", "secretRef": "ai"},
            {"name": "DEPLOY_SUMMARY", "value": "old note"},
        ]
        self.old = models.Revision(
            {
                "name": "pay--d",
                "properties": {
                    "createdTime": "2026-12-15T17:20:00Z",
                    "template": {"scale": {"minReplicas": 0}, "containers": [{**container,
                                                                               "env": env}]},
                },
            }
        )  # fmt: skip
        self.sent = None
        self.container_apps = self
        self.container_apps_revisions = self

    def get(self, rg, name):
        return self.app

    def get_revision(self, rg, name, revision):
        assert revision == "pay--d"
        return self.old

    def list_revisions(self, rg, name):
        return [self.old]

    def begin_update(self, rg, name, body):
        self.sent = body

        class Poller:
            def result(self):
                return None

        return Poller()


def test_azure_rollback_sends_the_old_containers_with_todays_scale_and_a_new_note():
    from app.adapters.executor.container_apps import AzureContainerApps

    azure = FakeAzure()
    AzureContainerApps(azure, "rg").redeploy("payments-api", "pay--d", "OpsPilot rollback")
    template = azure.sent["properties"]["template"]
    env = {e["name"]: e for e in template["containers"][0]["env"]}
    assert env["SERVICE_VERSION"]["value"] == "v1.4.1"  # the old code/config...
    assert env["FAULT_MODE"]["value"] == "none"
    assert env["APPLICATIONINSIGHTS_CONNECTION_STRING"] == {
        "name": "APPLICATIONINSIGHTS_CONNECTION_STRING",
        "secretRef": "ai",  # secrets stay references: no value is ever read or sent
    }
    assert env["DEPLOY_SUMMARY"]["value"] == "OpsPilot rollback"  # not the old note
    assert env["DEPLOYED_BY"]["value"] == "opspilot"
    assert template["scale"] == {"minReplicas": 1, "maxReplicas": 1}  # ...with today's scale
    assert "revisionSuffix" not in template  # Azure names the new revision
    assert azure.sent["location"] == "UAE North"


def test_azure_revisions_read_version_and_notes_from_the_environment():
    from app.adapters.executor.container_apps import AzureContainerApps

    [found] = AzureContainerApps(FakeAzure(), "rg").revisions("payments-api")
    assert found["name"] == "pay--d" and found["version"] == "v1.4.1"
    assert found["summary"] == "old note" and found["deployed_by"] is None
    assert found["created"].year == 2026  # a datetime, so revisions sort by time


def test_verify_without_an_action_says_so(ledger):
    check = ContainerAppsExecutor(FakePlatform(), ledger, KNOWN).verify()
    assert check["ok"] is False
