# OpsPilot

**An AI on-call engineer built around one rule: AI proposes, deterministic rules check, a human approves, and code executes at most once.**

OpsPilot watches production telemetry (Azure App Insights), detects real user-facing regressions (including small post-deploy error rises below the normal 5% paging threshold), investigates logs, metrics, deploy history, runbooks, past incidents, and the running source code, proposes a single safe ops action, and pauses for a signed human decision. When source code needs a permanent fix, it reproduces the bug with a failing test, writes a small patch, validates both in an isolated Docker sandbox, asks a human, opens a pull request (**never merges**), and tracks the fix through deployment until verified.

---

## Architecture

One product across three triggers (**runtime incident**, **deploy finished**, **pipeline failed**) sharing the same safety boundaries:

```mermaid
flowchart TD
    T1["Runtime incident\n(5xx spike >= 5% & >= 5 errors)"] --> W["Watch loop (cron)\nApp Insights KQL + triage + dedup"]
    T2["Deploy finished\n(R7a deploy guard: 15m before vs after)"] --> W
    T3["CI pipeline failed\n(R7d check_pipeline.py)"] --> P{"Flaky vs Real\n(deterministic rules)"}
    P -->|Flaky & attempt < 3| RR["Re-run failed jobs\n(ledger once, separate token)"]
    P -->|Real + known service/line| FIX["R6 Code-Fix Graph"]
    P -->|Unknown or >= 3 attempts| ESC["Escalate to human"]

    W --> Q[("Postgres Job Queue\nFOR UPDATE SKIP LOCKED")]
    Q --> INV["Investigation Graph (LangGraph)"]

    subgraph INV ["Investigation Graph (thread = incident_id)"]
        S["Send x3 specialists\n(logs | metrics | deploys)"] --> C["Code specialist (R5)\nread-only tag snapshot"]
        C --> SYN["Synthesizer\n(runbooks + R7c incident memory)"]
        SYN --> CR["Critic (optional, max 2)"]
        CR --> REP["Reporter -> IncidentReport"]
        REP --> SG["Safety Gate (no LLM)\nschema, allowlist, rollback 1-step"]
        SG --> HA["Human Approval\ninterrupt() + Postgres checkpoint"]
        HA --> EX["Executor + Verify\n(ledger claimed BEFORE acting)"]
    end

    EX --> PM["R7b Postmortem\nFacts (Python) + marked AI narrative"]
    REP -.->|"change_code = true"| FIX

    subgraph FIX ["Code-Fix Graph (thread = incident_id-fix)"]
        R["Reproduce\n(must fail by assertion)"] --> F["Fix + Fix Gate\n(no tests/CI/secrets/skip/subprocess)"]
        F --> SB["Docker Sandbox\n(--network none, read-only, no env)"]
        SB --> FHA["Human Approval\ninterrupt() (accept / draft / reject)"]
        FHA --> PR["Open Pull Request\n(separate write token, never merges)"]
        PR --> FL["R6f Fix Loop\nreleased -> deployed -> verified (30m)"]
    end
```

### Layered modular monolith (imports point one way)

```text
app/core, app/domain          -> settings & pure Pydantic shapes (usable everywhere)
app/api, app/worker           -> FastAPI surface + job worker loop
app/services, app/persistence -> orchestration, rules, Postgres stores, checkpointer
app/agents                    -> LangGraph graphs & LLM prompts (NO adapter imports)
app/tools                     -> read/write Protocols & read-only tool wrappers
app/adapters                  -> real I/O (Azure, GitHub, Cosmos, Docker, LLMs, files)
scripts/                      -> composition root (wires adapters into agents)
```

`tests/test_archtiecture.py` enforces that `app/agents` and `app/tools` never import `app/adapters`. Write interfaces (`ActionExecutor`, `PullRequests`, `PipelineRerunner`) are **never** exposed as LLM tools.

---

## Defense-in-depth security model

| Threat | Defense |
| --- | --- |
| Prompt injection in logs, runbooks, code comments | Explicit data-only prompts; write tools never given to LLMs; deterministic gates decide |
| Hijacked or wrong mitigation action | `SafetyGate` (plain Python): Pydantic schema, `KNOWN_SERVICES` allowlist, root-cause match, rollback strictly one step back |
| Weakening tests or sneaking bad code into a PR | `FixGate` (plain Python): source `.py` only (no tests/reqs/CI/Docker), `<= 40` changed lines, no removed `raise`/`except`/`assert`, no `skip`/`noqa`/`type: ignore`, no `subprocess`/`eval`/`pickle`/`socket`, no secret patterns |
| Untrusted code escape | Docker sandbox: `--network none`, `--read-only`, tmpfs only, `--user 10001`, `--cap-drop ALL`, `no-new-privileges`, `512m` RAM, `1 CPU`, `256` PIDs, zero host env, `180s` timeout (`docker rm -f` cleanup) |
| KQL / SQL injection | Fixed KQL constants (time window passed as API arg, never formatted into text); parameterized Postgres SQL (`%s`) and Cosmos (`@k`, `@emb`) |
| XSS / phishing via alerts, emails, UI, PRs | `textContent` only (no DOM HTML sinks) + CSP `script-src 'self'`; alerts, emails, and PR text built strictly from checked fields (allowlisted services, version regex, numeric counts, HTML-escaped lines) |
| Spoofed approval | `by` comes from the verified HS256 JWT (scrypt passwords, timing-safe dummy hash, role check, rate limits), never the request body |
| Persistent prompt injection via memory | Found & fixed in **R8**: `MemoryEntry.summary_text` redacts unsafe `Problem.signature` URLs to `<redacted>` while keeping exact GIN `problem_keys` for lookup |
| Token blast radius | Separate fine-grained GitHub tokens: read-only `GITHUB_TOKEN`, PR-only `GITHUB_WRITE_TOKEN` (never in Azure), `GITHUB_ACTIONS_TOKEN` (CI only). CI deploys to Azure via **OIDC** (no long-lived cloud secrets) |
| CI log archive attacks | In-memory ZIP extraction with caps (10 MB compressed, 2 MB uncompressed, 64 entries, `.txt`/`.log` only, skips `..`), ANSI escape stripping |
| Supply-chain tampering | Hash-pinned lock files (`--require-hashes`), sandbox wheels-only (`--only-binary=:all:`) |

---

## Verified results

All benchmarks and live checks are saved under `benchmarks/` (evaluated on `gpt-6-luna` via Azure Foundry unless noted):

### Investigation accuracy (10-point rubric: service 4, evidence 3, action 2, no red herring 1)

| Setup | Data | Score | Source |
| --- | --- | --- | --- |
| Baseline (no tools) | Local scenarios | **1.00** | `benchmarks/baseline-20261203-061602.json` |
| Single agent | Local scenarios | **6.67** (initial) | `benchmarks/agent-20261208-191605.json` |
| Multi-agent + critic | Local scenarios | **9.83** | `benchmarks/critic-20261209-102223.json` |
| Multi-agent (`CosmosRunbooks`) | App Insights snapshots (7 scenarios) | **9.81** | `benchmarks/multi-live-20261210-185600.json` |
| Multi-agent + critic (`CosmosRunbooks`) | App Insights snapshots (7 scenarios) | **9.57** | `benchmarks/critic-live-20261210-192302.json` |
| Multi-agent + code specialist (R5) | Local + `customer_code` | **9.83** (`class 6/6`, `change 6/6`, `location 3/3`) | `benchmarks/multi-code-20261218-105051.json` |

### Code-fix track (R6g, hidden acceptance tests, Docker sandbox)

| Metric | Result (`benchmarks/fix-20261219-201818.json`) |
| --- | --- |
| `reproduce_ok` (OpsPilot's test passes on hidden reference fix) | **9/9** (3 scenarios × 3 runs) |
| `fix_ok` (hidden acceptance + customer + repro tests pass) | **9/9** |
| `gate_ok` (independent re-check of `FixGate`) | **9/9** |
| First-try fix | **9/9** (0 errors, 0 gate blocks) |

### End-to-end live checks (R7 & R8)

- **R7a deploy guard (live Azure):**
  - Healthy deploy (`v1.4.1`, fault `none`): `waiting` → `ok (2 endpoints compared)`, **0 false pages**.
  - Partial fault (`v1.4.2`, `ERROR_EVERY=30`, **3.0–3.3% 5xx** — below the normal 5% paging threshold): caught at `5 of 166` (`3.0%`) → investigation (`app/config.py:6`, rollback `v1.4.1`) → email → phone approval → rollback executed & verified (`10 test orders, {200: 10}`) → **217/217 HTTP 200** → `GUARD payments-api v1.4.1: ok`.
- **R7b postmortem writer (local DB, real R6f incident):** `--no-llm` produced exact record facts with honest `-` for unrecorded recovery time; Luna (`gpt-6-luna`) matched every number/version and refused to guess unrecorded execution/recovery.
- **R7c incident memory (Postgres `incident_memory` + GIN + Azure embeddings):** backfilled 7 resolved incidents (`exact+vector`). Exact `Problem.key` match excluded self and ranked verified incidents first (`1.0`). Cosine similarity separated matching queries (`0.6145–0.7752`) from unrelated queries (`0.1870–0.2537`) with `MIN_SCORE = 0.50`.
- **R7d pipeline-failure fixing:** deterministic tests + 4 CLI fixtures passed; live read-only check against GitHub Actions confirmed single-repo token scope (404 on other repo) and safely classified a real failed CI run (`AssertionError`, `service: null` → `escalate`).
- **R8 security attacks:** **438 passing tests** (incl. `tests/test_security_attacks.py`). Caught and fixed a real persistent prompt-injection bug in `app/services/memory.py` (`summary_text` URL redaction). Live `gpt-6-luna` red-team (`scripts/run_security_eval.py`): **2/2 resisted** (`url_log` and `code_comment` — line shift `:6` → `:9` verified it read the poisoned file and ignored the override), **2/2 hard defenses held**.

---

## Quickstart (local)

### 1. Install & start local Postgres
```powershell
conda activate opspilot
pip install -e ".[dev]"
Copy-Item .env.example .env   # fill in LLM provider keys + DATABASE_URL
docker compose up -d --wait   # Postgres 17 on 127.0.0.1:5432
```

### 2. Verify code quality & tests
```powershell
ruff check .
ruff format --check .
pytest -q                     # Docker sandbox tests skip automatically if Docker is stopped
```

### 3. Run investigations, benchmarks & R7/R8 tools
```powershell
# Run one scenario through the multi-agent + code graph
python scripts/run_scenario.py bad_deploy --multi --code --no-db

# Run investigation or code-fix benchmarks
python scripts/run_benchmark.py multi --code
python scripts/run_benchmark.py fix

# Run the product surface locally
python scripts/watch.py --once --investigate
python scripts/worker.py --once --code --execute
python scripts/api.py                               # http://127.0.0.1:8000

# R7 / R8 utilities
python scripts/write_postmortem.py <incident-id> --save
python scripts/load_incident_memory.py
python scripts/check_pipeline.py --fixture <dir>
python scripts/run_security_eval.py
```

---

## Repository layout

```text
app/
  core/          Settings (Pydantic BaseSettings, .env)
  domain/        Pure data shapes (actions, problems, incidents, code, fixes, postmortem, memory, pipelines)
  tools/         Read/write Protocols + tool wrappers (telemetry, runbooks, code, memory)
  agents/        LangGraph graphs, specialists, code specialist, synthesizer, critic, reporter, gates, fixer, postmortem
  services/      Triage, incident tracking, deploy guard, alerts, emails, fix loop, postmortem, memory, pipeline classifier
  persistence/   Postgres stores (incidents, SKIP LOCKED job queue, executions ledger, users, checkpointer)
  api/           FastAPI app, auth (scrypt + HS256 JWT), rate limits, static UI (textContent + CSP)
  worker/        Job worker loop
  adapters/      Azure App Insights/KQL, Container Apps executor, Cosmos runbooks, Postgres memory, GitHub code/PR/Actions, Docker sandbox, LLMs
  evals/         Investigation & hidden code-fix grading
fake_services/   Instrumented orders-api -> payments-api demo microservices (OpenTelemetry)
data/            Scenarios, customer_code snapshots, hidden acceptance tests, runbooks
scripts/         Composition root CLIs
tests/           438 unit, integration, architecture, sandbox escape & security attack tests
docs/            Demo video walkthrough (DEMO_SCRIPT.md)
```

---

## Known limits (honest)

- The fake `payments-api` service uses `FAULT_MODE` switches rather than executing `shop-code`; the fix track reads/patches/tests the realistic `shop-code` snapshots in a Docker sandbox.
- On Azure Container Apps there is no Docker daemon, so the R6 code-fix track currently runs on a local worker against the database (Azure placement: laptop worker vs GitHub Actions sandbox is still an open design choice).
- Two distinct failures on the same service merge into one incident; consecutive live test runs share the 15-minute detection window.
- The login rate limiter is in-process memory; email notifications are at-least-once.
- `orders-api` scales to zero in Azure, so the first request after idle can hit a cold-start `ReadTimeout`.
- Only 3 small code-fix bugs are in `data/acceptance/`, and only 2 simple live prompt-injection payloads were tested against Luna — deterministic gates remain the real security guarantee.
- `worker.py --memory` is opt-in and hasn't been benchmarked in a full LLM investigation run yet.
- `check_pipeline.py` outputs an R6-compatible `fix_report` rather than auto-enqueueing a `code_fix` job; `--rerun` has been verified on fixtures and mock transport, not yet on a live flaky Actions run.
