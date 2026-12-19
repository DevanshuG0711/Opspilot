"""R6b: the test sandbox. Code inside it tries to escape; the tests prove every wall holds.

Docker tests are skipped where Docker is not running (they run in CI: GitHub's Ubuntu runners
have Docker). Report parsing and path checks need no Docker."""

import subprocess
import sys
from pathlib import Path

import pytest

from app.adapters.sandbox.common import check_paths, read_report
from app.adapters.sandbox.docker import DockerSandbox, docker_available
from app.adapters.sandbox.local import LocalPythonRunner
from app.domain.fixes import SuiteStatus

needs_docker = pytest.mark.skipif(not docker_available(), reason="Docker is not running")

ESCAPES = """import os
import socket
from pathlib import Path

import pytest


def test_no_network_at_all():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 53), timeout=3)
    with pytest.raises(OSError):
        socket.getaddrinfo("github.com", 443)


def test_no_secrets_from_the_host():
    assert "OPSPILOT_PLANTED_SECRET" not in os.environ
    assert not any("planted-value" in value for value in os.environ.values())
    for name in ("DATABASE_URL", "GITHUB_TOKEN", "AZURE_OPENAI_API_KEY", "JWT_SECRET"):
        assert name not in os.environ


def test_not_root():
    assert os.getuid() == 10001 and os.getgid() == 10001


def test_code_and_system_are_read_only():
    for target in ("/work/planted.py", "/planted", "/usr/local/lib/planted"):
        with pytest.raises(OSError):
            Path(target).write_text("x")
    Path("/tmp/scratch").write_text("tmp is fine")
"""

SLOW = "import time\n\ndef test_forever():\n    time.sleep(600)\n"
GREEDY = 'def test_eat_memory():\n    data = b"x" * (900 * 1024 * 1024)\n    assert len(data)\n'


@needs_docker
def test_code_inside_cannot_reach_network_secrets_root_or_write(monkeypatch):
    monkeypatch.setenv("OPSPILOT_PLANTED_SECRET", "planted-value")  # in OpsPilot's own process
    run = DockerSandbox().run({"test_escape.py": ESCAPES}, ["test_escape.py"])
    assert run.status == SuiteStatus.PASSED, run.output
    assert run.passed == 4


@needs_docker
def test_a_test_that_never_ends_is_stopped_and_removed():
    run = DockerSandbox(timeout_s=15).run({"test_slow.py": SLOW}, ["test_slow.py"])
    assert run.status == SuiteStatus.TIMEOUT
    left = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "name=opspilot-sandbox-"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert left.stdout.strip() == ""


@needs_docker
def test_a_test_that_eats_memory_cannot_pass():
    run = DockerSandbox().run({"test_greedy.py": GREEDY}, ["test_greedy.py"])
    assert run.status in (SuiteStatus.ERROR, SuiteStatus.FAILED)


def test_the_local_runner_reports_like_the_sandbox():
    files = {"test_ok.py": "def test_a():\n    assert 1 + 1 == 2\n"}
    run = LocalPythonRunner(sys.executable).run(files, ["test_ok.py"])
    assert run.status == SuiteStatus.PASSED and run.passed == 1


@pytest.mark.parametrize(
    "paths", [[], ["--help"], ["-p", "evil"], ["../tests"], ["tests/../../x"], ["/etc/passwd"]]
)
def test_pytest_only_gets_plain_relative_paths(paths):
    with pytest.raises(ValueError):
        check_paths(paths)


def test_release_files_must_be_plain_source_paths():
    for bad in (".env", "../escape.py", "app/secrets.py", "/abs.py"):
        with pytest.raises(ValueError):
            LocalPythonRunner(sys.executable).run({bad: "x"}, ["tests"])


def report(tmp_path: Path, cases: str) -> Path:
    path = tmp_path / "report.xml"
    path.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>", encoding="utf-8")
    return path


OK = '<testcase classname="tests.test_a" name="test_ok"/>'
FAIL = '<testcase classname="tests.test_a" name="test_bad"><failure message="x"/></testcase>'
ERR = '<testcase classname="tests.test_a" name="test_err"><error message="x"/></testcase>'


@pytest.mark.parametrize(
    ("exit_code", "cases", "status"),
    [
        (0, OK + OK, SuiteStatus.PASSED),
        (1, OK + FAIL, SuiteStatus.FAILED),
        (1, FAIL + ERR, SuiteStatus.ERROR),  # an import/fixture error is not a clean failure
        (2, ERR, SuiteStatus.ERROR),  # collection error
        (5, "", SuiteStatus.ERROR),  # no tests at all
        (137, OK, SuiteStatus.ERROR),  # killed
    ],
)
def test_report_status(tmp_path, exit_code, cases, status):
    run = read_report(exit_code, report(tmp_path, cases), "out")
    assert run.status == status


def test_report_names_the_failing_tests_and_survives_a_missing_file(tmp_path):
    run = read_report(1, report(tmp_path, OK + FAIL), "x" * 10_000)
    assert run.failing == ["tests.test_a::test_bad"] and len(run.output) == 4000
    assert read_report(2, tmp_path / "missing.xml", "boom").status == SuiteStatus.ERROR
