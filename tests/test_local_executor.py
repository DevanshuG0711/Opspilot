from app.adapters.executor.local import LocalExecutor, active_fault


class FakePlatform:
    """Same operations as LocalPlatform, in memory: no processes are started."""

    def __init__(self, running=True):
        services = {"payments-api": {"version": "v1.4.2"}, "orders-api": {"version": "v2.3.0"}}
        self.state = {"scenario": "x", "services": services, "executed": {}} if running else {}
        self.ops = []

    def load(self):
        return self.state

    def save(self, state):
        self.state = state

    def restart(self, service):
        self.ops.append(("restart", service))

    def deploy(self, service, version):
        self.ops.append(("deploy", service, version))

    def free_disk(self, service):
        self.ops.append(("free_disk", service))

    def probe(self):
        return [200, 200, 502]


def action(kind, service="payments-api", to_version=None):
    return {"type": kind, "service": service, "to_version": to_version, "reason": "x"}


def test_each_action_maps_to_one_platform_operation():
    platform = FakePlatform()
    executor = LocalExecutor(platform)
    executor.execute(action("restart"), "k1")
    executor.execute(action("rollback", to_version="v1.4.1"), "k2")
    executor.execute(action("free_disk_space"), "k3")
    assert platform.ops == [
        ("restart", "payments-api"),
        ("deploy", "payments-api", "v1.4.1"),
        ("free_disk", "payments-api"),
    ]


def test_same_key_twice_acts_only_once():
    platform = FakePlatform()
    executor = LocalExecutor(platform)
    assert executor.execute(action("restart"), "inc-1")["status"] == "done"
    again = executor.execute(action("restart"), "inc-1")  # e.g. the graph step was retried
    assert again["status"] == "already_attempted"
    assert platform.ops == [("restart", "payments-api")]


def test_bad_requests_fail_without_touching_anything():
    platform = FakePlatform()
    executor = LocalExecutor(platform)
    for bad in (
        action("investigate_further"),
        action("drop_database"),
        action("restart", service="billing-api"),
        action("rollback", to_version=None),
    ):
        assert executor.execute(bad, f"key-{bad['type']}")["status"] == "failed"
    assert platform.ops == []
    assert platform.state["executed"] == {}  # nothing recorded either


def test_platform_not_running_is_a_clear_failure():
    result = LocalExecutor(FakePlatform(running=False)).execute(action("restart"), "k")
    assert result["status"] == "failed"
    assert "not running" in result["detail"]


def test_verify_needs_every_test_order_to_succeed():
    check = LocalExecutor(FakePlatform()).verify()
    assert check["ok"] is False  # one 502 out of three
    assert "502" in check["detail"]


def test_a_release_bug_disappears_on_another_version_but_a_leak_does_not():
    release_bug = {"version": "v1.4.2", "fault": "errors", "fault_in_version": "v1.4.2"}
    assert active_fault(release_bug) == "errors"
    assert active_fault({**release_bug, "version": "v1.4.1"}) == "none"  # rolled back
    leak = {"version": "v1.4.1", "fault": "memory_leak", "fault_in_version": None}
    assert active_fault(leak) == "memory_leak"  # every version leaks
