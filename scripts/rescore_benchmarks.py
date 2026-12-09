"""Re-score every saved benchmark with the current scorer. No LLM calls, so it costs nothing.

Usage: python scripts/rescore_benchmarks.py
Files are only read, never changed: the saved scores stay as the historical record.
"""

import json
from collections import defaultdict
from pathlib import Path

from app.evals.scoring import score_answer

SCENARIOS = Path("data/scenarios")
answers = {p.name: json.loads((p / "answer.json").read_text("utf-8")) for p in SCENARIOS.iterdir()}

print(f"{'file':32} {'old':>5} {'new':>5}   per scenario (new)")
for path in sorted(Path("benchmarks").glob("*.json")):
    report = json.loads(path.read_text("utf-8"))
    rows = [r for r in report["rows"] if not r.get("failed") and "answer_text" in r]
    if not rows:
        continue
    per_scenario = defaultdict(list)
    for r in rows:
        per_scenario[r["scenario"]].append(
            score_answer(r["answer_text"], answers[r["scenario"]], r.get("report"))
        )
    new = [s["score"] for scores in per_scenario.values() for s in scores]
    old = sum(r["score"] for r in rows) / len(rows)
    detail = "  ".join(
        f"{name}={'/'.join(str(s['score']) for s in scores)}"
        for name, scores in sorted(per_scenario.items())
    )
    print(f"{path.name:32} {old:5.1f} {sum(new) / len(new):5.1f}   {detail}")
