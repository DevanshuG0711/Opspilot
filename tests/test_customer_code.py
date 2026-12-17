"""R5b: the customer codebase the agent reads, and the code part of every answer key."""

import ast
import json
from pathlib import Path

import pytest

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.domain.code import allowed_path
from app.tools.code_tools import make_code_tools, running_version

CODE_ROOT = Path("data/customer_code")
SCENARIOS = sorted(p for p in Path("data/scenarios").iterdir() if p.is_dir())
CLASSES = {"code", "config", "infra", "dependency", "flaky"}
# Words that would hand the agent the answer: the code must not label its own problem.
GIVEAWAYS = ("fault_mode", "leak", "never removed", "red herring", "todo", "fixme", "answer")

code = LocalCodeSnapshots(CODE_ROOT, KNOWN_SERVICES)
all_files = sorted(p for p in CODE_ROOT.rglob("*") if p.is_file())


def key_of(folder: Path) -> dict:
    return json.loads((folder / "answer.json").read_text(encoding="utf-8"))["code"]


@pytest.mark.parametrize("folder", SCENARIOS, ids=lambda p: p.name)
def test_every_running_and_previous_version_has_code(folder):
    telemetry = LocalTelemetry(folder)
    for service in KNOWN_SERVICES:
        for version in running_version(telemetry, service):
            assert code.files(service, version), f"{folder.name}: no code for {service} {version}"


@pytest.mark.parametrize("folder", SCENARIOS, ids=lambda p: p.name)
def test_answer_key_points_at_real_lines_of_the_running_version(folder):
    key = key_of(folder)
    assert key["class"] in CLASSES and set(key["also_accept_class"]) <= CLASSES
    assert isinstance(key["change_code"], bool)
    assert key["locations"] or not key["change_code"], "a code change needs a location"
    telemetry = LocalTelemetry(folder)
    for where in key["locations"]:
        version, _ = running_version(telemetry, where["service"])
        lines = code.text(where["service"], version, where["file"]).splitlines()
        assert where["contains"] in lines[where["line"] - 1], f"{folder.name}: {where}"


@pytest.mark.parametrize("folder", SCENARIOS, ids=lambda p: p.name)
def test_live_answer_keys_have_the_same_code_block(folder):
    assert key_of(Path("data/live_scenarios") / folder.name) == key_of(folder)


def test_customer_code_is_readable_valid_and_gives_nothing_away():
    assert len(all_files) > 40
    for path in all_files:
        rel = path.relative_to(CODE_ROOT).as_posix().split("/", 2)[2]  # after service/version/
        assert allowed_path(rel), f"the reader would hide {path}"
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".py":
            ast.parse(text)
        for word in GIVEAWAYS:
            assert word not in text.lower(), f"{path} says '{word}'"


ERRORS_SEEN_IN_LOGS = {  # message in the scenario logs -> service whose code logs it
    "database connection pool exhausted": "payments-api",
    "cannot write receipt: no space left on device": "payments-api",
    "invalid charge request: unknown field": "payments-api",
    "card gateway unreachable: connection refused": "payments-api",
    "high memory usage": "payments-api",
    "order cache misconfigured: ORDER_CACHE_URL is not set": "orders-api",
    "payments call timed out": "orders-api",
    "payments call failed": "orders-api",
}


@pytest.mark.parametrize(("message", "service"), ERRORS_SEEN_IN_LOGS.items())
def test_log_messages_lead_to_the_line_that_writes_them(message, service):
    folder = Path("data/scenarios/orders_bad_config")  # runs orders v2.3.0, payments v1.4.2
    tools = {t.name: t for t in make_code_tools(code, LocalTelemetry(folder))}
    out = tools["search_code"].invoke({"service": service, "text": message})
    assert ".py:" in out, out
