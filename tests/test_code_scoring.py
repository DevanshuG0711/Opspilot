import json
from pathlib import Path

import pytest

from app.evals.scoring import clean_path, score_code, summarize_code


def key(name: str) -> dict:
    return json.loads(Path(f"data/scenarios/{name}/answer.json").read_text(encoding="utf-8"))


def report(cause, change, *locations):
    found = [{"service": s, "file": f, "line": n, "reason": "x"} for s, f, n in locations]
    return {"cause_class": cause, "change_code": change, "code_locations": found}


def test_right_class_change_and_line_score_everything():
    r = report("config", True, ("payments-api", "app/config.py", 6))
    assert score_code(r, key("bad_deploy")) == {
        "cause_class": "config",
        "class_ok": True,
        "change_ok": True,
        "location_ok": True,
    }


def test_also_accepted_class_counts_and_a_line_nearby_is_the_same_code():
    r = report("code", True, ("payments-api", "app/config.py", 8))  # 2 lines off
    assert score_code(r, key("bad_deploy"))["class_ok"] is True
    assert score_code(r, key("bad_deploy"))["location_ok"] is True
    far = report("code", True, ("payments-api", "app/config.py", 11))  # GATEWAY_TIMEOUT_S
    assert score_code(far, key("bad_deploy"))["location_ok"] is False


def test_blaming_the_red_herring_diff_loses_class_and_change():
    # disk_full: the v1.4.2 pool change is in the diff but did not cause it
    r = report("config", True, ("payments-api", "app/config.py", 6))
    s = score_code(r, key("disk_full"))
    assert (s["class_ok"], s["change_ok"], s["location_ok"]) == (False, False, None)


def test_mitigation_and_code_fix_are_scored_apart():
    # memory_leak: restart now (action), and the code must change (charges.py:51)
    r = report("code", True, ("payments-api", "app/charges.py", 51))
    assert score_code(r, key("memory_leak"))["location_ok"] is True
    wrong_file = report("code", True, ("payments-api", "app/monitoring.py", 51))
    assert score_code(wrong_file, key("memory_leak"))["location_ok"] is False


@pytest.mark.parametrize(
    "written",
    ["app/config.py", "`app/config.py`", "./app/config.py", "payments-api/app/config.py",
     "payments-api/v1.4.2/app/config.py", "app\\config.py"],
)  # fmt: skip
def test_paths_are_compared_the_way_models_write_them(written):
    assert clean_path(written, "payments-api") == "app/config.py"


def test_nothing_to_score_gives_none():
    assert score_code(None, key("bad_deploy")) is None
    old_report = {"root_cause_service": "payments-api", "evidence": [], "action": {}}
    assert score_code(old_report, key("bad_deploy")) is None  # saved before R5
    assert score_code(report("code", True), {"root_cause_service": "x"}) is None


def test_summary_counts_only_what_applies():
    scores = [
        score_code(report("config", True, ("payments-api", "app/config.py", 6)), key("bad_deploy")),
        score_code(report("infra", False), key("disk_full")),  # no lines to point at
        None,  # a failed or pre-R5 run
    ]
    assert summarize_code(scores) == {
        "runs": 2,
        "class": "2/2",
        "change": "2/2",
        "location": "1/1",
    }
