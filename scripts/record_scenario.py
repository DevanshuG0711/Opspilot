"""Record a scenario from the real fake services: start them with faults, send traffic, save data.

Usage:
    python scripts/record_scenario.py <name> [--orders-fault MODE] [--payments-fault MODE]
                                             [--orders-version V] [--payments-version V]
                                             [--requests 20]

Writes logs + metrics into data/scenarios/<name>/. deploys.jsonl is copied from data/deploys.jsonl
unless the folder already has its own. alert.json and answer.json are written by hand.
Logs go to a temp folder (LOG_DIR), so the normal logs/ folder is left alone.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

SERVICES = {  # name -> (uvicorn app, port)
    "payments-api": ("fake_services.payments_api.main:app", 8002),
    "orders-api": ("fake_services.orders_api.main:app", 8001),
}

parser = argparse.ArgumentParser()
parser.add_argument("name")
parser.add_argument("--orders-fault", default="none")
parser.add_argument("--payments-fault", default="none")
parser.add_argument("--orders-version")  # version written in the logs; default: the service's
parser.add_argument("--payments-version")
parser.add_argument("--requests", type=int, default=20)
args = parser.parse_args()

folder = Path("data/scenarios") / args.name
folder.mkdir(parents=True, exist_ok=True)
log_dir = Path(tempfile.mkdtemp(prefix="opspilot-record-"))
faults = {"orders-api": args.orders_fault, "payments-api": args.payments_fault}
versions = {"orders-api": args.orders_version, "payments-api": args.payments_version}


def wait_healthy(port: int, seconds: float = 20) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    sys.exit(f"service on port {port} did not become healthy (is the port already in use?)")


procs = []
try:
    for service, (app, port) in SERVICES.items():
        env = {**os.environ, "FAULT_MODE": faults[service], "LOG_DIR": str(log_dir)}
        if versions[service]:  # must match the newest deploy in the scenario's deploys.jsonl
            env["SERVICE_VERSION"] = versions[service]
        cmd = [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port)]
        procs.append(
            subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        )
        wait_healthy(port)
    print(f"services up with faults {faults}; sending {args.requests} requests")

    statuses = []
    with httpx.Client(timeout=5) as client:
        for _ in range(args.requests):
            statuses.append(client.post("http://127.0.0.1:8001/orders").status_code)
            time.sleep(0.2)
    print("status codes:", {s: statuses.count(s) for s in sorted(set(statuses))})

    for service, (_, port) in SERVICES.items():
        snapshot = httpx.get(f"http://127.0.0.1:{port}/metrics", timeout=5).json()
        (folder / f"metrics_{service}.json").write_text(json.dumps(snapshot, indent=2), "utf-8")
        log_file = log_dir / f"{service}.jsonl"
        if log_file.exists():
            shutil.copy(log_file, folder / f"{service}.jsonl")
        else:  # a service that got no traffic writes no log file
            (folder / f"{service}.jsonl").write_text("", "utf-8")
finally:
    for p in procs:
        p.terminate()
    for p in procs:
        p.wait(timeout=10)
    shutil.rmtree(log_dir, ignore_errors=True)

if not (folder / "deploys.jsonl").exists():
    shutil.copy("data/deploys.jsonl", folder / "deploys.jsonl")
print("saved:", sorted(p.name for p in folder.iterdir()))
