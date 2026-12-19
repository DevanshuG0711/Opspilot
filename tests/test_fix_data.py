"""R6a: search/replace edits, and the hidden acceptance data matches the scenarios.

Running the customer's tests needs their own dependencies: scripts/check_customer_tests.py
(and from R6b the Docker sandbox) does that. Here: everything that needs no customer runtime."""

import json
from pathlib import Path

import pytest

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.domain.fixes import Edit, apply_edits
from app.tools.code_tools import running_version

ACCEPTANCE = Path("data/acceptance")
SCENARIOS = Path("data/scenarios")
code = LocalCodeSnapshots(Path("data/customer_code"), KNOWN_SERVICES)
cases = sorted(p for p in ACCEPTANCE.iterdir() if p.is_dir())

FILES = {"app/config.py": "SIZE = 5\nWAIT = 5\n", "app/main.py": "print('hi')\n"}


def test_edits_apply_in_order_to_a_copy():
    edits = [Edit(file="app/config.py", old="SIZE = 5", new="SIZE = 20")]
    changed = apply_edits(FILES, edits)
    assert changed["app/config.py"] == "SIZE = 20\nWAIT = 5\n"
    assert FILES["app/config.py"] == "SIZE = 5\nWAIT = 5\n"  # the original is untouched
    assert changed["app/main.py"] == FILES["app/main.py"]


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (Edit(file="app/config.py", old="= 5", new="= 6"), "occurs 2 times"),
        (Edit(file="app/config.py", old="SIZE = 7", new="x"), "occurs 0 times"),
        (Edit(file="app/config.py", old="", new="x"), "empty"),
        (Edit(file="app/new.py", old="x", new="y"), "no file"),
        (Edit(file="../app/config.py", old="SIZE", new="x"), "not allowed"),
        (Edit(file=".env", old="KEY", new="x"), "not allowed"),
    ],
)
def test_an_edit_that_could_land_anywhere_else_is_refused(edit, message):
    with pytest.raises(ValueError, match=message):
        apply_edits(FILES, [edit])


def test_every_scenario_whose_code_must_change_has_an_acceptance_test():
    must_change = {
        s.name
        for s in SCENARIOS.iterdir()
        if json.loads((s / "answer.json").read_text(encoding="utf-8"))["code"]["change_code"]
    }
    assert {c.name for c in cases} == must_change


@pytest.mark.parametrize("case", cases, ids=lambda p: p.name)
def test_acceptance_targets_the_running_release_and_its_fix_applies(case):
    spec = json.loads((case / "acceptance.json").read_text(encoding="utf-8"))
    telemetry = LocalTelemetry(SCENARIOS / case.name)
    assert running_version(telemetry, spec["service"])[0] == spec["version"]
    release = {
        path: code.text(spec["service"], spec["version"], path)
        for path in code.files(spec["service"], spec["version"])
    }
    fixed = apply_edits(release, [Edit(**e) for e in spec["reference_fix"]])
    assert fixed != release
    assert all(not p.startswith("tests/") for p in fixed if fixed[p] != release[p])
    assert (case / "test_acceptance.py").is_file()


def test_the_code_tools_cannot_reach_the_acceptance_tests():
    for service in KNOWN_SERVICES:
        for version in ("v1.4.1", "v1.4.2", "v2.2.0", "v2.3.0", "v2.4.0"):
            try:
                files = code.files(service, version)
            except ValueError:
                continue  # that service has no such release
            assert not any("acceptance" in f for f in files)
