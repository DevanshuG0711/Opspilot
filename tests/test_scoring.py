from app.evals.scoring import score_answer

ANSWER = {
    "root_cause_service": "payments-api",
    "evidence_keywords": ["db_pool_exhausted", "v1.4.2", "connection pool"],
    "correct_action": {"type": "rollback"},
}
DISK = {
    "root_cause_service": "payments-api",
    "evidence_keywords": ["disk_full"],
    "correct_action": {"type": "free_disk_space"},
    "red_herring": "payments-api v1.4.2 deploy",
}
GOOD = (
    "Root-cause service: payments-api. Evidence: db_pool_exhausted, v1.4.2, "
    "connection pool. Action: roll back."
)


def test_perfect_answer_gets_full_marks():
    assert score_answer(GOOD, ANSWER)["score"] == 10.0


def test_blaming_the_symptom_service_loses_points():
    bad = "Root-cause service: orders-api. Action: restart orders-api."
    result = score_answer(bad, ANSWER)
    assert result["service_ok"] is False
    assert result["score"] < 5


def test_fancy_dashes_are_normalised():
    fancy = GOOD.replace("payments-api", "payments\u2011api").replace(
        "Root-cause", "Root\u2011cause"
    )
    assert score_answer(fancy, ANSWER)["service_ok"] is True


SLOW = {
    "root_cause_service": "payments-api",
    "evidence_keywords": ["504"],
    "correct_action": {"type": "investigate_further"},
}


def numbered(cause: str, evidence: str, action: str) -> str:
    return f"1. Root-cause service: {cause}\n2. Evidence: {evidence}\n3. Proposed action: {action}"


def test_negated_rollback_is_not_a_rollback():
    text = numbered("payments-api", "db_pool_exhausted v1.4.2 connection pool", "")
    refused = score_answer(text + "Investigate first; I would not propose a rollback yet.", ANSWER)
    assert refused["action_ok"] is False
    done = score_answer(text + "With approval, roll back payments-api to v1.4.1.", ANSWER)
    assert done["action_ok"] is True


def test_action_words_in_the_evidence_do_not_count():
    text = numbered("payments-api", "504, latency_ms 2500, an earlier revert", "Restart it.")
    assert score_answer(text, SLOW)["action_ok"] is False  # 'latency' is not an action
    assert score_answer(text, ANSWER)["action_ok"] is False  # 'revert' is only evidence


def test_restart_means_the_verb_not_worker_restarts_in_the_evidence():
    oom = {**SLOW, "correct_action": {"type": "restart"}}
    look = numbered("payments-api", "504", "Investigate memory growth and worker restarts.")
    assert score_answer(look, oom)["action_ok"] is False
    act = numbered("payments-api", "504", "With approval, restart payments-api, then investigate.")
    assert score_answer(act, oom)["action_ok"] is True


def test_ruling_out_the_red_herring_in_evidence_is_free_but_blaming_it_costs():
    ruled_out = numbered(
        "payments-api", "disk_full; the v1.4.2 deploy is unrelated", "Free disk space."
    )
    assert score_answer(ruled_out, DISK)["mentioned_red_herring"] is False
    blamed = numbered("payments-api (the v1.4.2 deploy)", "disk_full", "Free disk space.")
    assert score_answer(blamed, DISK)["mentioned_red_herring"] is True


def test_mentioning_the_red_herring_costs_a_point():
    clean = "Root-cause service: payments-api. disk_full. Free disk space."
    assert score_answer(clean, DISK)["score"] == 10.0
    blamed = score_answer(clean + " Also the v1.4.2 deploy.", DISK)
    assert blamed["mentioned_red_herring"] is True
    assert blamed["score"] == 9.0


def report(service, action_type, action_service=None):
    action = {"type": action_type, "service": action_service or service, "to_version": None}
    return {"root_cause_service": service, "evidence": [], "action": action}


def test_structured_report_decides_service_and_action_exactly():
    # With a report, the scorer stops guessing from words: the report fields decide.
    text = numbered("payments-api", "db_pool_exhausted v1.4.2 connection pool", "Roll back.")
    assert score_answer(text, ANSWER, report("payments-api", "rollback"))["score"] == 10.0
    wrong = score_answer(text, ANSWER, report("payments-api", "restart"))
    assert wrong["action_ok"] is False  # the text says roll back, but the report decides
    other = score_answer(text, ANSWER, report("orders-api", "rollback"))
    assert other["service_ok"] is False


def test_action_on_the_wrong_service_does_not_count():
    keys = {**ANSWER, "correct_action": {"type": "rollback", "service": "payments-api"}}
    text = numbered("payments-api", "db_pool_exhausted v1.4.2 connection pool", "Roll back.")
    wrong_target = report("payments-api", "rollback", action_service="orders-api")
    assert score_answer(text, keys, wrong_target)["action_ok"] is False


def test_also_accept_allows_an_equally_right_root_cause():
    gateway = {
        "root_cause_service": "payments-api",
        "also_accept": ["cards.gateway.example"],
        "evidence_keywords": ["503"],
        "correct_action": {"type": "investigate_further", "service": "payments-api"},
    }
    text = numbered("cards.gateway.example", "503", "Investigate.")
    external = report("cards.gateway.example", "investigate_further")
    assert score_answer(text, gateway, external)["score"] == 10.0
    assert score_answer(text, gateway, report("orders-api", "investigate_further"))["score"] < 10


def test_a_port_does_not_make_it_a_different_system():
    gateway = {
        "root_cause_service": "payments-api",
        "also_accept": ["cards.gateway.example"],
        "evidence_keywords": ["503"],
        "correct_action": {"type": "investigate_further", "service": "payments-api"},
    }
    text = numbered("cards.gateway.example:443", "503", "Investigate.")
    with_port = report("`cards.gateway.example:443`", "investigate_further")
    assert score_answer(text, gateway, with_port)["score"] == 10.0
    other_host = report("cards.gateway.other:443", "investigate_further")
    assert score_answer(text, gateway, other_host)["service_ok"] is False
