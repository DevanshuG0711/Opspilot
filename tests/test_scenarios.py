import json
from pathlib import Path

SCENARIOS = Path("data/scenarios")
REQUIRED_FILES = [
    "alert.json",
    "answer.json",
    "orders-api.jsonl",
    "payments-api.jsonl",
    "metrics_orders-api.json",
    "metrics_payments-api.json",
    "deploys.jsonl",
]


def scenario_dirs():
    return [p for p in SCENARIOS.iterdir() if p.is_dir()]


def test_each_scenario_has_all_files():
    dirs = scenario_dirs()
    assert dirs
    for d in dirs:
        for name in REQUIRED_FILES:
            assert (d / name).exists(), f"{d.name} is missing {name}"


def test_rollback_target_matches_deploy_history():
    for d in scenario_dirs():
        answer = json.loads((d / "answer.json").read_text(encoding="utf-8"))
        if answer["correct_action"]["type"] != "rollback":
            continue
        lines = (d / "deploys.jsonl").read_text(encoding="utf-8").splitlines()
        deploys = [json.loads(line) for line in lines if line.strip()]
        match = [
            x
            for x in deploys
            if x["service"] == answer["root_cause_service"]
            and x["version"] == answer["root_cause_version"]
        ]
        assert match, "root-cause deploy not found in history"
        assert match[-1]["previous_version"] == answer["correct_action"]["to_version"]


def test_evidence_keywords_really_appear_in_the_data():
    names = [
        "orders-api.jsonl",
        "payments-api.jsonl",
        "metrics_orders-api.json",
        "metrics_payments-api.json",
    ]
    for d in scenario_dirs():
        answer = json.loads((d / "answer.json").read_text(encoding="utf-8"))
        text = " ".join((d / n).read_text(encoding="utf-8") for n in names)
        for keyword in answer["evidence_keywords"]:
            assert keyword in text, f"{d.name}: '{keyword}' not found in the data"
