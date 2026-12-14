"""R4a: run a scenario fully in Docker: the fake services AND OpsPilot (api, worker, watch).

Usage:
    python scripts/stack.py up <scenario>     build if needed, start (or switch to) that scenario
    python scripts/stack.py status
    python scripts/stack.py logs <container>  e.g. worker, watch, api, payments-api
    python scripts/stack.py down              stop the containers (Postgres and its data stay)
Switching scenario = `up` with another name: compose recreates only the containers whose
version or fault changed, like a deploy. Stop scripts/local_platform.py first (same port 8001).
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from app.adapters.executor.local import active_fault

FOLDERS = [Path("data/scenarios"), Path("data/triage_scenarios")]
SERVICES = {"payments-api": "PAYMENTS", "orders-api": "ORDERS"}
APP = ["payments-api", "orders-api", "api", "worker", "watch"]

parser = argparse.ArgumentParser()
parser.add_argument("command", choices=["up", "status", "logs", "down"])
parser.add_argument("name", nargs="?")
args = parser.parse_args()


def scenario_env(name: str) -> dict[str, str]:
    """platform.json -> the variables compose.yaml reads (versions, faults, noise)."""
    found = [f / name / "platform.json" for f in FOLDERS if (f / name / "platform.json").exists()]
    if not found:
        sys.exit(f"no scenario {name!r} in {', '.join(map(str, FOLDERS))}")
    spec = json.loads(found[0].read_text(encoding="utf-8"))
    env = {"OPSPILOT_SCENARIO": name}
    for service, prefix in SERVICES.items():
        s = spec[service]
        env[f"{prefix}_VERSION"] = s["version"]
        env[f"{prefix}_FAULT"] = active_fault(s)  # a fault bound to another version is off
        env[f"{prefix}_EXTRA"] = s.get("extra_faults", "")
    return env


def compose(*cmd: str, env: dict | None = None) -> None:
    full = ["docker", "compose", "--profile", "app", *cmd]
    code = subprocess.run(full, check=False, env={**os.environ, **(env or {})}).returncode
    if code:
        sys.exit(code)


if args.command == "up":
    if not args.name:
        sys.exit("which scenario? e.g. python scripts/stack.py up bad_deploy")
    env = scenario_env(args.name)
    print(" ".join(f"{k}={v}" for k, v in env.items() if v))
    compose("up", "-d", "--build", "--wait", env=env)
elif args.command == "status":
    compose("ps", "--format", "table {{.Service}}\t{{.Status}}\t{{.Ports}}")
elif args.command == "logs":
    compose("logs", "--tail", "60", *([args.name] if args.name else []))
else:
    compose("stop", *APP)
