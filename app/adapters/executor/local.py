"""Local platform + executor: the fake services as background processes, like a tiny Container Apps.

LocalPlatform starts, stops, restarts and "deploys" versions of the fake services.
LocalExecutor carries out an approved action on it (at most once) and checks that it helped.
In R4 a Container Apps executor replaces this, behind the same ActionExecutor interface.
"""

import json
import os
import signal
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path("logs/platform")  # state, service logs and disk files (logs/ is git-ignored)
APPS = {  # payments first: orders calls it
    "payments-api": ("fake_services.payments_api.main:app", 8002),
    "orders-api": ("fake_services.orders_api.main:app", 8001),
}
HEALTHY_DISK, FULL_DISK = 41, 97
WRITE_ACTIONS = {"restart", "rollback", "free_disk_space"}
# Send telemetry every 1-10 s instead of 5-60 s: stop() kills processes hard, so whatever is
# still waiting in the batch is lost.
FAST_EXPORT = {
    "OTEL_BSP_SCHEDULE_DELAY": "1000",  # spans (requests, dependencies), ms
    "OTEL_BLRP_SCHEDULE_DELAY": "1000",  # log records, ms
    "OTEL_METRIC_EXPORT_INTERVAL": "10000",  # metrics, ms
}


def active_fault(spec: dict) -> str:
    """A fault bound to a version (a bug in that release) is gone when another version runs.
    Unbound faults (memory leak, full disk, outside outage) stay whatever version runs."""
    bound = spec.get("fault_in_version")
    if bound and bound != spec["version"]:
        return "none"
    return spec.get("fault") or "none"


def health(port: int) -> dict | None:
    try:
        return httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).json()
    except (httpx.HTTPError, ValueError):
        return None


class LocalPlatform:
    def __init__(self, root: Path = ROOT, env: dict | None = None):
        self.root = Path(root)
        self.state_file = self.root / "state.json"
        self.env = env or {}  # extra environment for every service process

    @classmethod
    def from_settings(cls, settings) -> "LocalPlatform":
        """With an App Insights connection string, the services also send telemetry there."""
        secret = settings.applicationinsights_connection_string
        if not secret:
            return cls()  # telemetry stays in the local log files only
        return cls(
            env={"APPLICATIONINSIGHTS_CONNECTION_STRING": secret.get_secret_value(), **FAST_EXPORT}
        )

    # --- state (what should be running) ---

    def load(self) -> dict:
        if not self.state_file.exists():
            return {}
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def save(self, state: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def disk_file(self, service: str) -> Path:
        return self.root / f"disk_{service}.txt"

    # --- processes ---

    def up(self, scenario: str, specs: dict) -> None:
        self.down()
        for service, (_, port) in APPS.items():
            if health(port):
                raise RuntimeError(f"port {port} is already in use: stop that {service} first")
        started = datetime.now(UTC).isoformat()  # live investigations look from here on
        state = {"scenario": scenario, "started_at": started, "services": {}, "executed": {}}
        self.root.mkdir(parents=True, exist_ok=True)
        for service in APPS:
            spec = {"fault": "none", "fault_in_version": None, **specs[service]}
            full = spec["fault"] == "disk_full"
            self.disk_file(service).write_text(str(FULL_DISK if full else HEALTHY_DISK))
            state["services"][service] = spec
        self.save(state)
        for service in APPS:
            self.start(service)

    def start(self, service: str) -> None:
        state = self.load()
        spec = state["services"][service]
        app, port = APPS[service]
        env = {
            **os.environ,
            **self.env,
            "FAULT_MODE": active_fault(spec),
            "EXTRA_FAULTS": spec.get("extra_faults", ""),  # R2c noise, next to the main fault
            "SERVICE_VERSION": spec["version"],
            "LOG_DIR": str(self.root),
            "DISK_FILE": str(self.disk_file(service)),
        }
        cmd = [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port)]
        # Detached: the services keep running after this script exits.
        if os.name == "nt":
            extra = {
                "creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            }
        else:
            extra = {"start_new_session": True}
        with (self.root / f"{service}.out").open("ab") as out:
            proc = subprocess.Popen(cmd, env=env, stdout=out, stderr=subprocess.STDOUT, **extra)
        spec["pid"] = proc.pid
        self.save(state)
        self.wait(port, up=True)

    def stop(self, service: str) -> None:
        state = self.load()
        spec = state.get("services", {}).get(service, {})
        _, port = APPS[service]
        pid = spec.get("pid")
        # Only kill the pid while its port still answers as this service: a dead service's
        # old pid could have been reused by an unrelated program.
        if pid and (health(port) or {}).get("service") == service:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass  # already gone
            self.wait(port, up=False)
        spec["pid"] = None
        if state:
            self.save(state)

    def down(self) -> None:
        if self.load():
            for service in APPS:
                self.stop(service)

    def wait(self, port: int, up: bool, seconds: float = 20) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if bool(health(port)) == up:
                return
            time.sleep(0.3)
        raise RuntimeError(f"port {port} did not {'come up' if up else 'shut down'}")

    # --- operations the executor uses ---

    def restart(self, service: str) -> None:
        self.stop(service)
        self.start(service)

    def deploy(self, service: str, version: str) -> None:
        state = self.load()
        state["services"][service]["version"] = version
        self.save(state)
        self.restart(service)

    def free_disk(self, service: str) -> None:
        self.disk_file(service).write_text(str(HEALTHY_DISK))  # "deleted old logs and temp files"

    def probe(self, orders: int = 6) -> list[int]:
        """Send a few real orders end to end (orders -> payments), as a user would."""
        statuses = []
        with httpx.Client(timeout=5) as client:
            for _ in range(orders):
                try:
                    statuses.append(client.post("http://127.0.0.1:8001/orders").status_code)
                except httpx.HTTPError:
                    statuses.append(0)  # no answer at all
                time.sleep(0.2)
        return statuses

    def status(self) -> dict:
        state = self.load()
        services = state.get("services", {})
        return {
            "scenario": state.get("scenario"),
            "started_at": state.get("started_at"),
            "services": {
                name: {
                    "running": bool(health(APPS[name][1])),
                    "version": spec["version"],
                    "fault": active_fault(spec),
                    "disk_used_percent": int(self.disk_file(name).read_text() or 0)
                    if self.disk_file(name).exists()
                    else None,
                }
                for name, spec in services.items()
            },
            "executed": state.get("executed", {}),
        }


def failed(detail: str) -> dict:
    return {"status": "failed", "detail": detail}


class LocalExecutor:
    """ActionExecutor for the local platform. At most once per key: a write action never repeats,
    even if the graph step is retried (a second restart could hurt more than a missed one)."""

    def __init__(self, platform: LocalPlatform):
        self.platform = platform

    def execute(self, action: dict, key: str) -> dict:
        state = self.platform.load()
        if not state:
            return failed("local platform is not running: python scripts/local_platform.py up")
        if key in state["executed"]:
            first = state["executed"][key]["at"]
            return {"status": "already_attempted", "detail": f"first attempt at {first}"}

        kind, service = action.get("type"), action.get("service")
        if kind not in WRITE_ACTIONS:
            return failed(f"not a write action: {kind!r}")
        if service not in state["services"]:
            return failed(f"unknown service {service!r}")
        if kind == "rollback" and not action.get("to_version"):
            return failed("a rollback needs a to_version")

        # Written down BEFORE acting: if we crash halfway, a retry will not act a second time.
        state["executed"][key] = {"action": action, "at": datetime.now(UTC).isoformat()}
        self.platform.save(state)
        try:
            if kind == "restart":
                self.platform.restart(service)
            elif kind == "rollback":
                self.platform.deploy(service, action["to_version"])
            else:
                self.platform.free_disk(service)
        except Exception as exc:  # noqa: BLE001 - report it, never crash the graph
            return failed(f"{kind} {service} failed: {exc}")
        target = f" to {action['to_version']}" if kind == "rollback" else ""
        return {"status": "done", "detail": f"{kind} {service}{target}"}

    def verify(self) -> dict:
        statuses = self.platform.probe()
        counts = dict(sorted(Counter(statuses).items()))
        ok = all(200 <= s < 300 for s in statuses)
        return {"ok": ok, "detail": f"{len(statuses)} test orders, status codes {counts}"}
