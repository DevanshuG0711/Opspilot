from app.agents.safety_gate import check_action, make_gate

SERVICES = {"orders-api", "payments-api"}


DEPLOYS = [
    {"ts": "2026-11-22", "service": "payments-api", "version": "v1.4.1", "previous_version": "v1.4.0"},
    {"ts": "2026-11-26", "service": "payments-api", "version": "v1.4.2", "previous_version": "v1.4.1"},
]  # fmt: skip


class FakeTelemetry:
    """Only deploy history matters to the gate."""

    def __init__(self):
        self.asked = []

    def get_deploys(self, service):
        self.asked.append(service)
        return [d for d in DEPLOYS if d["service"] == service]


def report(action_type, service="payments-api", to_version=None, root="payments-api"):
    action = {"type": action_type, "service": service, "to_version": to_version, "reason": "x"}
    return {"root_cause_service": root, "evidence": ["e"], "action": action}


def gate(r):
    return check_action(r, SERVICES, FakeTelemetry())


def test_investigate_needs_nothing():
    assert gate(report("investigate_further")) == {"status": "no_action", "reasons": []}


def test_reports_with_and_without_r5_code_fields_are_both_checked():
    # report() has no code fields, like reports saved before R5: the gate only needs the action
    old = gate(report("restart"))
    location = {"service": "payments-api", "file": "app/charges.py", "line": 51, "reason": "x"}
    new = gate(
        report("restart")
        | {"cause_class": "code", "change_code": True, "code_locations": [location]}
    )
    assert old == new == {"status": "needs_approval", "reasons": []}


def test_a_valid_write_action_goes_to_a_human():
    assert gate(report("restart"))["status"] == "needs_approval"
    assert gate(report("free_disk_space"))["status"] == "needs_approval"
    assert gate(report("rollback", to_version="v1.4.1"))["status"] == "needs_approval"


def test_rollback_only_one_step_back_from_the_running_version():
    too_far = gate(report("rollback", to_version="v1.4.0"))
    assert too_far["status"] == "blocked"
    assert "from v1.4.2 to v1.4.1" in too_far["reasons"][0]
    assert gate(report("rollback", to_version=None))["status"] == "blocked"


def test_rollback_without_any_deploy_history_is_blocked():
    r = report("rollback", service="orders-api", to_version="v2.2.0", root="orders-api")
    assert "no deploy history" in gate(r)["reasons"][0]


def test_unknown_services_and_path_tricks_are_blocked_before_any_lookup():
    telemetry = FakeTelemetry()
    for bad in ("billing-api", "../../etc", "payments-api; rm -rf /"):
        decision = check_action(report("restart", service=bad, root=bad), SERVICES, telemetry)
        assert decision["status"] == "blocked"
    assert telemetry.asked == []  # never reached the data layer


def test_acting_on_a_service_that_is_not_the_root_cause_is_blocked():
    # e.g. restarting the caller that only shows the symptom
    decision = gate(report("restart", service="orders-api", root="payments-api"))
    assert decision["status"] == "blocked"
    assert "root cause is payments-api" in decision["reasons"][0]


def test_actions_outside_the_catalog_are_blocked():
    # a prompt-injected or hallucinated action never reaches a human as an option
    decision = gate(report("drop_database"))
    assert decision["status"] == "blocked"
    assert "schema" in decision["reasons"][0]


def test_to_version_only_makes_sense_for_a_rollback():
    assert gate(report("restart", to_version="v1.4.1"))["status"] == "blocked"


def test_fancy_dashes_and_capitals_are_not_false_blocks():
    assert gate(report("restart", service="Payments‑API"))["status"] == "needs_approval"


def test_make_gate_binds_services_and_telemetry():
    g = make_gate(SERVICES, FakeTelemetry())
    assert g(report("restart"))["status"] == "needs_approval"
