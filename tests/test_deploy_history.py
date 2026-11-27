import json
from pathlib import Path

DEPLOYS = Path("data/deploys.jsonl")


def test_every_deploy_has_required_fields():
    required = {"ts", "service", "version", "previous_version", "deployed_by", "summary"}
    lines = DEPLOYS.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) >= 4
    for line in lines:
        assert required <= json.loads(line).keys()
