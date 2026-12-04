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


def test_mentioning_the_red_herring_costs_a_point():
    clean = "Root-cause service: payments-api. disk_full. Free disk space."
    assert score_answer(clean, DISK)["score"] == 10.0
    blamed = score_answer(clean + " Also the v1.4.2 deploy.", DISK)
    assert blamed["mentioned_red_herring"] is True
    assert blamed["score"] == 9.0
