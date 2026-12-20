"""R7d: inspect failed GitHub Actions runs (or local fixtures) and decide the safe next step.

Default is READ-ONLY (classifies flaky vs real vs unknown and prints the decision).
- `--rerun` lets a flaky run (attempt < --max-attempts, default 3) be re-run at most once per
  run attempt via the execution ledger.
- Real failures emit an R6-compatible `fix_report` (or escalate if no known service/source line
  can be found).
- Uses `GITHUB_ACTIONS_TOKEN` (separate from `GITHUB_TOKEN` / `GITHUB_WRITE_TOKEN`).

Usage:
    python scripts/check_pipeline.py --fixture DIR [--run-id ID] [--rerun]
    python scripts/check_pipeline.py --repo owner/name [--run-id ID] [--rerun] [--limit 5]
"""

import argparse
import json
import sys
from contextlib import nullcontext

from app.adapters.pipelines.github import GitHubActionsReader, GitHubActionsRerunner
from app.adapters.pipelines.local import LocalPipelineFixture
from app.adapters.telemetry.local import KNOWN_SERVICES
from app.core.config import get_settings
from app.domain.pipelines import MAX_ATTEMPTS
from app.persistence.executions import InMemoryExecutionLedger
from app.persistence.stores import open_stores
from app.services.pipeline_fix import handle_pipeline_failure

parser = argparse.ArgumentParser()
parser.add_argument("--repo", help="GitHub repo owner/name (defaults to CODE_REPO)")
parser.add_argument("--run-id", type=int, help="inspect one specific workflow run id")
parser.add_argument("--fixture", help="local folder with <run_id>.json and <run_id>.log")
parser.add_argument("--limit", type=int, default=5, help="max recent failed runs to inspect")
parser.add_argument("--rerun", action="store_true", help="actually re-run flaky failed jobs")
parser.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
parser.add_argument("--json", action="store_true", help="print decisions as JSON")
args = parser.parse_args()

settings = get_settings()
if args.fixture:
    fixture = LocalPipelineFixture(args.fixture)
    reader = fixture
    rerunner = fixture if args.rerun else None
else:
    repo = args.repo or settings.code_repo
    if not repo:
        sys.exit("set --repo owner/name, CODE_REPO, or --fixture DIR")
    token = (
        settings.github_actions_token.get_secret_value() if settings.github_actions_token else None
    )
    if args.rerun and not token:
        sys.exit("--rerun needs GITHUB_ACTIONS_TOKEN (Actions write permission)")
    reader = GitHubActionsReader(repo, token=token)
    rerunner = GitHubActionsRerunner(repo, token) if args.rerun else None

use_db = bool(settings.database_url) and not args.fixture
with open_stores(settings.database_url.get_secret_value()) if use_db else nullcontext() as db:
    ledger = db.executions if db else InMemoryExecutionLedger()
    run_ids = (
        [args.run_id]
        if args.run_id is not None
        else [int(r["run_id"]) for r in reader.failed_runs(limit=args.limit)]
    )
    if not run_ids:
        print("no failed pipeline runs found")
        sys.exit(0)
    for rid in run_ids:
        decision = handle_pipeline_failure(
            reader,
            rid,
            KNOWN_SERVICES,
            rerunner=rerunner,
            ledger=ledger,
            max_attempts=args.max_attempts,
        )
        if args.json:
            print(json.dumps(decision.model_dump(mode="json"), indent=2))
            continue
        print(
            f"run {decision.run_id} (attempt {decision.attempt}): "
            f"{decision.verdict.kind} -> {decision.action} | {decision.reason}"
        )
        if decision.rerun_result:
            print(f"  rerun: {decision.rerun_result}")
        if decision.fix_report:
            locs = [
                f"{loc['service']} {loc['file']}:{loc['line']}"
                for loc in decision.fix_report["code_locations"]
            ]
            print(f"  fix_report ready: {', '.join(locs)}")
