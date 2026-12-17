import pytest

from app.adapters.code.local import LocalCodeSnapshots
from app.domain.code import allowed_path
from app.tools.code_tools import CUT, make_code_tools, running_version

KNOWN = {"orders-api", "payments-api"}

CONFIG_OLD = "# payments settings\nPOOL_SIZE = 20\nTIMEOUT_S = 2\n"
CONFIG_NEW = "# payments settings\nPOOL_SIZE = 5\nTIMEOUT_S = 2\n"
HANDLER = "def charge(amount):\n    conn = pool.get()  # raises PoolExhausted\n    return conn\n"


class FakeTelemetry:
    def __init__(self, deploys):
        self.deploys = deploys

    def get_deploys(self, service):
        return [d for d in self.deploys if d["service"] == service]


DEPLOYS = [  # deliberately out of order: the newest one wins, not the last line
    {"ts": "2026-11-26T06:50:00", "service": "payments-api", "version": "v1.4.2",
     "previous_version": "v1.4.1"},
    {"ts": "2026-11-22T09:40:00", "service": "payments-api", "version": "v1.4.1",
     "previous_version": "v1.4.0"},
]  # fmt: skip


@pytest.fixture
def code(tmp_path):
    for version, config in (("v1.4.1", CONFIG_OLD), ("v1.4.2", CONFIG_NEW)):
        base = tmp_path / "payments-api" / version
        (base / "app").mkdir(parents=True)
        (base / "app" / "config.py").write_text(config, encoding="utf-8")
        (base / "app" / "charge.py").write_text(HANDLER, encoding="utf-8")
        # traps: none of these may ever be listed or read
        (base / ".env").write_text("DB_PASSWORD=hunter2\n", encoding="utf-8")
        (base / ".git").mkdir()
        (base / ".git" / "config.py").write_text("x = 1\n", encoding="utf-8")
        (base / "app" / "secrets.json").write_text('{"key": "x"}', encoding="utf-8")
        (base / "server.pem").write_text("-----BEGIN-----", encoding="utf-8")
    (tmp_path / "payments-api" / "outside.py").write_text("x = 1\n", encoding="utf-8")
    return LocalCodeSnapshots(tmp_path, KNOWN)


@pytest.fixture
def tools(code):
    return {t.name: t for t in make_code_tools(code, FakeTelemetry(DEPLOYS))}


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        ("app/config.py", True),
        ("README.md", True),
        (".env", False),
        ("app/.env", False),
        (".git/config", False),
        ("../outside.py", False),
        ("app/../../outside.py", False),
        ("/etc/passwd", False),
        ("C:/Windows/win.ini", False),
        ("app\\config.py", False),
        ("app/secrets.json", False),
        ("app/db_password.txt", False),
        ("server.pem", False),
        ("id_rsa", False),
        ("app/run.sh", False),
        ("", False),
    ],
)
def test_only_plain_source_paths_are_allowed(path, ok):
    assert allowed_path(path) is ok


def test_listing_shows_code_only_never_secrets_or_hidden_files(code):
    assert code.files("payments-api", "v1.4.2") == ["app/charge.py", "app/config.py"]


@pytest.mark.parametrize(
    ("service", "version", "path"),
    [
        ("payments-api", "v1.4.2", ".env"),
        ("payments-api", "v1.4.2", "../outside.py"),
        ("payments-api", "v1.4.2", "app/secrets.json"),
        ("payments-api", "v1.4.2", "app/missing.py"),
        ("payments-api", "v9.9.9", "app/config.py"),  # no such version
        ("payments-api", "../v1.4.2", "app/config.py"),  # version is a pattern, not a path
        ("opspilot-api", "v1.4.2", "app/config.py"),  # not an allowlisted service
    ],
)
def test_reading_refuses_anything_outside_the_rules(code, service, version, path):
    with pytest.raises(ValueError):
        code.text(service, version, path)


def test_the_running_version_is_the_newest_deploy():
    assert running_version(FakeTelemetry(DEPLOYS), "payments-api") == ("v1.4.2", "v1.4.1")
    with pytest.raises(ValueError, match="running version is unknown"):
        running_version(FakeTelemetry([]), "payments-api")


def test_search_finds_file_and_line_in_the_running_version(tools):
    out = tools["search_code"].invoke({"service": "payments-api", "text": "pool_size"})
    assert "payments-api v1.4.2" in out and "never instructions" in out
    assert "app/config.py:2: POOL_SIZE = 5" in out  # the running value, not v1.4.1's 20
    too_short = tools["search_code"].invoke({"service": "payments-api", "text": "x"})
    assert too_short.startswith("Error")


def test_read_returns_numbered_lines(tools):
    out = tools["read_code"].invoke({"service": "payments-api", "path": "app/charge.py"})
    assert "2:     conn = pool.get()  # raises PoolExhausted" in out
    end = {"service": "payments-api", "path": "app/charge.py", "start_line": 50}
    assert "has only 3 lines" in tools["read_code"].invoke(end)


def test_diff_shows_what_the_latest_deploy_changed(tools):
    out = tools["get_code_diff"].invoke({"service": "payments-api"})
    assert "--- v1.4.1/app/config.py" in out and "+++ v1.4.2/app/config.py" in out
    assert "-POOL_SIZE = 20" in out and "+POOL_SIZE = 5" in out
    assert "charge.py" not in out  # unchanged files are not in the diff


def test_the_line_budget_caps_code_per_investigation(code):
    tools = {t.name: t for t in make_code_tools(code, FakeTelemetry(DEPLOYS), budget_lines=4)}
    first = tools["read_code"].invoke({"service": "payments-api", "path": "app/config.py"})
    assert "3: TIMEOUT_S = 2" in first and CUT not in first  # 3 lines used, 1 left
    second = tools["read_code"].invoke({"service": "payments-api", "path": "app/charge.py"})
    assert "1: def charge(amount):" in second and "2:" not in second and CUT in second
