"""Run every saved structured report through the safety gate. No LLM calls, read-only.

Usage: python scripts/replay_gate.py

Shows, on real agent outputs, what the gate would have done: let correct actions through
to a human (or need nothing), and block wrong ones. A correct action that gets blocked is
a false block: the gate is too strict.
"""

import json
from collections import Counter
from pathlib import Path

from app.adapters.telemetry.local import KNOWN_SERVICES, LocalTelemetry
from app.agents.safety_gate import make_gate

SCENARIOS = Path("data/scenarios")
answers = {p.name: json.loads((p / "answer.json").read_text("utf-8")) for p in SCENARIOS.iterdir()}
gates = {name: make_gate(KNOWN_SERVICES, LocalTelemetry(SCENARIOS / name)) for name in answers}

totals = Counter()
for path in sorted(Path("benchmarks").glob("*.json")):
    rows = [r for r in json.loads(path.read_text("utf-8"))["rows"] if r.get("report")]
    for r in rows:
        decision = gates[r["scenario"]](r["report"])
        action = r["report"]["action"]
        expected = answers[r["scenario"]]["correct_action"]
        right = action["type"] == expected["type"] and action.get("to_version") in (
            None,
            expected.get("to_version"),
        )
        kind = "correct" if right else "wrong"
        totals[(kind, decision["status"])] += 1
        if (right and decision["status"] == "blocked") or (not right):
            why = "; ".join(decision["reasons"]) or "-"
            print(
                f"{path.name:30} {r['scenario']:22} {kind:7} {action['type']:20} "
                f"{decision['status']:15} {why}"
            )

print("\nproposed action  gate decision      count")
for (kind, status), n in sorted(totals.items()):
    print(f"{kind:16} {status:18} {n}")
