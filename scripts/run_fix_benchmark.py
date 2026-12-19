"""R6g: benchmark the code-fix track (reproduce -> fix) against the hidden acceptance tests.

Usage (through the main benchmark script):
    python scripts/run_benchmark.py fix [scenario ...] [--runs N]
Scenarios = those with an answer key in data/acceptance (the code bugs). Each run starts from
the SAME saved report (newest `*-code-*` benchmark), uses the local customer code and the
Docker sandbox, and the LLM from .env. Grades (app/evals/fix_grading.py), apart from the
10-point score: reproduce_ok, fix_ok, gate_ok; plus tries and gate blocks. Saved to
benchmarks/fix-<time>.json.
"""

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from app.adapters.code.local import LocalCodeSnapshots
from app.adapters.llm.factory import build_chat_model
from app.adapters.sandbox.docker import DockerSandbox, docker_available
from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.agents.fixer import make_fixer
from app.agents.reproduce import make_reproducer
from app.core.config import get_settings
from app.domain.fixes import changed_lines
from app.evals.fix_grading import (
    gate_blocks,
    grade_fix,
    grade_gate,
    grade_repro,
    load_spec,
    rate,
    saved_code_report,
)

ACCEPTANCE = Path("data/acceptance")
SCENARIOS = Path("data/scenarios")
PAUSE_SECONDS = 5  # let the per-minute LLM limit refill between runs

args = [a for a in sys.argv[2:]]
runs = 3
if "--runs" in args:
    runs = int(args[args.index("--runs") + 1])
    del args[args.index("--runs") : args.index("--runs") + 2]
names = sorted(p.name for p in ACCEPTANCE.iterdir() if (p / "acceptance.json").exists())
if args:
    unknown = set(args) - set(names)
    if unknown:
        sys.exit(f"no answer key for {sorted(unknown)}; have {names}")
    names = [n for n in names if n in args]
if not docker_available():
    sys.exit("Docker is not running: start Docker Desktop (the tests run in its sandbox)")

code = LocalCodeSnapshots(Path("data/customer_code"), KNOWN_SERVICES)
sandbox = DockerSandbox()
model = build_chat_model(get_settings())
reproducer = make_reproducer(model, code, sandbox, KNOWN_SERVICES)
fixer = make_fixer(model, code, sandbox)


def mark(value) -> str:
    return "-" if value is None else ("y" if value else "n")


rows = []
for name in names:
    found = saved_code_report(name)
    if found is None:
        sys.exit(f"no saved code report for {name}: run run_benchmark.py multi --code first")
    report, source = found
    spec, hidden = load_spec(ACCEPTANCE / name)
    for n in range(1, runs + 1):
        started = time.monotonic()
        row = {"scenario": name, "run": n, "report_from": source, "error": None}
        repro = fix = None
        try:
            repro = reproducer(report, LocalTelemetry(SCENARIOS / name))
            fix = fixer(report, repro) if repro.accepted else None
            row["reproduce_ok"] = grade_repro(code, sandbox, spec, repro)
            row["fix_ok"] = grade_fix(code, sandbox, spec, hidden, repro, fix)
            row["gate_ok"] = grade_gate(code, fix)
        except Exception as exc:  # noqa: BLE001 - one broken run must not end the benchmark
            row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            row |= {"reproduce_ok": False, "fix_ok": False, "gate_ok": None}
        added, removed = changed_lines(fix.diff) if fix and fix.accepted else ([], [])
        row |= {
            "repro_accepted": bool(repro and repro.accepted),
            "repro_tries": len(repro.attempts) if repro else 0,
            "fix_accepted": bool(fix and fix.accepted),
            "fix_tries": len(fix.attempts) if fix else 0,
            "gate_blocks": gate_blocks(fix),
            "changed": f"+{len(added)} -{len(removed)}",
            "seconds": round(time.monotonic() - started),
            "repro": repro.model_dump(mode="json") if repro else None,
            "fix": fix.model_dump(mode="json") if fix else None,
        }
        rows.append(row)
        print(
            f"{name:<18} run {n}  repro {mark(row['reproduce_ok'])} ({row['repro_tries']} tries)"
            f"  fix {mark(row['fix_ok'])} ({row['fix_tries']} tries)  gate {mark(row['gate_ok'])}"
            f" (blocks {row['gate_blocks']})  {row['changed']}  {row['seconds']}s"
            + (f"  ERROR {row['error']}" if row["error"] else ""),
            flush=True,
        )
        time.sleep(PAUSE_SECONDS)

summary = {key: rate(rows, key) for key in ("reproduce_ok", "fix_ok", "gate_ok")} | {
    "first_try_fix": f"{sum(r['fix_tries'] == 1 and r['fix_ok'] for r in rows)}/{len(rows)}",
    "gate_blocks": sum(r["gate_blocks"] for r in rows),
    "errors": sum(1 for r in rows if r["error"]),
}
per_scenario = {
    name: {
        k: rate([r for r in rows if r["scenario"] == name], k) for k in ("reproduce_ok", "fix_ok")
    }
    for name in names
}
print("\nSUMMARY", json.dumps(summary))
for name, rates in per_scenario.items():
    print(f"  {name:<18} reproduce {rates['reproduce_ok']}  fix {rates['fix_ok']}")
out = Path("benchmarks") / f"fix-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
out.write_text(
    json.dumps({"mode": "fix", "runs": runs, "summary": summary, "per_scenario": per_scenario,
                "rows": rows}, indent=2),
    encoding="utf-8",
)  # fmt: skip
print(f"saved: {out}")
