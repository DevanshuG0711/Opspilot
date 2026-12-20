"""R7d: classify failed CI runs (flaky vs real vs unknown) and decide the safe next step.

Plain Python rules, no LLM required:
- Logs are ALWAYS data, never instructions. We strip ANSI codes and keep only a bounded excerpt.
- Real code/test failure signals beat flaky hints (never waste retries on real bugs).
- Flaky runs re-run ONLY while `attempt < max_attempts` (default 3), claimed in the execution
  ledger BEFORE acting so retries cannot double-trigger the same run attempt.
- Real failures produce an R6-compatible `fix_report` when an allowlisted service and version
  can be identified; otherwise they honestly escalate to a human.
"""

import re
from collections.abc import Callable

from app.domain.code import VERSION, allowed_path
from app.domain.pipelines import (
    MAX_ATTEMPTS,
    FailureKind,
    PipelineAction,
    PipelineDecision,
    PipelineRun,
    PipelineVerdict,
)
from app.tools.interfaces import PipelineReader, PipelineRerunner

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# Matches typical pytest / Python tracebacks like `payments-api/app/db.py:26` or `app/db.py:26`
FILE_LINE = re.compile(r"([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.py):(\d+)")
# Matches release tag/version hints in logs or workflow names, e.g. payments-api-v1.4.2
TAG_VERSION = re.compile(r"\b([a-z0-9-]+)-(v\d+\.\d+\.\d+)\b")

REAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("AssertionError", re.compile(r"\bAssertionError\b")),
    ("SyntaxError", re.compile(r"\bSyntaxError\b")),
    ("IndentationError", re.compile(r"\bIndentationError\b")),
    ("ImportError", re.compile(r"\bImportError\b")),
    ("ModuleNotFoundError", re.compile(r"\bModuleNotFoundError\b")),
    ("NameError", re.compile(r"\bNameError\b")),
    ("TypeError", re.compile(r"\bTypeError\b")),
    ("AttributeError", re.compile(r"\bAttributeError\b")),
    ("pytest FAILED", re.compile(r"^(?:\d{4}-\d{2}-\d{2}T[\d:.]+Z\s+)?FAILED\s+\S+", re.MULTILINE)),
    ("ruff check error", re.compile(r"\bFound\s+\d+\s+error", re.IGNORECASE)),
    ("mypy error", re.compile(r"\berror:\s+.+\[.+\]")),
]

FLAKY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ConnectionResetError", re.compile(r"\bConnectionResetError\b")),
    ("ReadTimeout", re.compile(r"\bReadTimeout\b")),
    ("TimeoutException", re.compile(r"\bTimeoutException\b")),
    ("ECONNRESET", re.compile(r"\bECONNRESET\b")),
    ("ETIMEDOUT", re.compile(r"\bETIMEDOUT\b")),
    ("HTTP 502", re.compile(r"\b502\s+Bad\s+Gateway\b", re.IGNORECASE)),
    ("HTTP 503", re.compile(r"\b503\s+Service\s+Unavailable\b", re.IGNORECASE)),
    ("HTTP 504", re.compile(r"\b504\s+Gateway\s+Timeout\b", re.IGNORECASE)),
    ("rate limit", re.compile(r"\brate\s+limit(?:ed| exceeded)?\b", re.IGNORECASE)),
    ("DNS temp failure", re.compile(r"Temporary failure in name resolution", re.IGNORECASE)),
    ("runner shutdown", re.compile(r"runner has received a shutdown signal", re.IGNORECASE)),
    ("container killed", re.compile(r"container was killed", re.IGNORECASE)),
]

IMPORTANT_LINE = re.compile(
    r"(FAILED |Error:|AssertionError|SyntaxError|ImportError|ModuleNotFoundError|"
    r"TypeError|NameError|AttributeError|Timeout|ECONNRESET|ETIMEDOUT|"
    r"502|503|504|rate limit|shutdown signal|Found \d+ error)",
    re.IGNORECASE,
)


def strip_ansi(text: str) -> str:
    return ANSI.sub("", text or "")


def excerpt_log(raw_log: str, *, max_lines: int = 80, max_chars: int = 4000) -> str:
    """Keep matching error lines plus the tail of the log, stripped and size-bounded."""
    lines = strip_ansi(raw_log).splitlines()
    picked = [line for line in lines if IMPORTANT_LINE.search(line)]
    tail = lines[-25:]
    combined = picked[-(max_lines - min(len(tail), 25)) :] if max_lines > 25 else picked
    seen = set()
    out: list[str] = []
    for line in combined + tail:
        if line in seen:
            continue
        seen.add(line)
        out.append(line[:300])
        if len(out) >= max_lines:
            break
    text = "\n".join(out)
    return text if len(text) <= max_chars else text[-max_chars:]


def _infer_service_and_version(
    run: PipelineRun, log_text: str, known_services: set[str]
) -> tuple[str | None, str | None]:
    clean = strip_ansi(log_text)
    for svc, ver in TAG_VERSION.findall(f"{run.workflow}\n{run.head_branch}\n{clean}"):
        if svc in known_services and VERSION.match(ver):
            return svc, ver
    service = None
    haystack = " ".join([run.workflow, run.head_branch, *run.failed_jobs, clean])
    for known in sorted(known_services):
        if known in haystack:
            service = known
            break
    version = None
    for match in re.findall(r"\bv\d+\.\d+\.\d+\b", f"{run.workflow} {run.head_branch} {clean}"):
        if VERSION.match(match):
            version = match
            break
    return service, version


def _infer_locations(log_text: str, service: str | None, known_services: set[str]) -> list[dict]:
    locations: list[dict] = []
    seen: set[tuple[str, str, int]] = set()
    for raw_path, line_str in FILE_LINE.findall(strip_ansi(log_text)):
        loc_service = service
        rel_path = raw_path
        first, _, rest = raw_path.partition("/")
        if first in known_services and rest:
            loc_service, rel_path = first, rest
        if not loc_service or not allowed_path(rel_path):
            continue
        # Skip test files as fix targets; the R6 fix gate only allows source edits.
        if rel_path.startswith("tests/") or "/tests/" in rel_path:
            continue
        line_no = int(line_str)
        key = (loc_service, rel_path, line_no)
        if key in seen:
            continue
        seen.add(key)
        locations.append(
            {
                "service": loc_service,
                "file": rel_path,
                "line": line_no,
                "reason": "referenced in failed pipeline log",
            }
        )
        if len(locations) >= 3:
            break
    return locations


def classify_failure(run: PipelineRun, log_text: str, known_services: set[str]) -> PipelineVerdict:
    """Classify a failed pipeline run deterministically from log text."""
    clean = strip_ansi(log_text)
    real_hits = [name for name, pat in REAL_PATTERNS if pat.search(clean)]
    flaky_hits = [name for name, pat in FLAKY_PATTERNS if pat.search(clean)]
    service, version = _infer_service_and_version(run, clean, known_services)
    locations = _infer_locations(clean, service, known_services)

    if real_hits:
        return PipelineVerdict(
            kind=FailureKind.REAL,
            reason=f"real failure signals detected: {', '.join(real_hits[:4])}",
            signals=real_hits,
            service=service,
            version=version,
            code_locations=locations,
        )
    if flaky_hits:
        return PipelineVerdict(
            kind=FailureKind.FLAKY,
            reason=f"transient failure signals detected: {', '.join(flaky_hits[:4])}",
            signals=flaky_hits,
            service=service,
            version=version,
        )
    return PipelineVerdict(
        kind=FailureKind.UNKNOWN,
        reason="no clear flaky or real failure pattern in logs",
        signals=[],
        service=service,
        version=version,
        code_locations=locations,
    )


def build_fix_report(run: PipelineRun, verdict: PipelineVerdict) -> dict | None:
    """Build an R6-compatible report dict when a known service + code location exist."""
    if not verdict.service or not verdict.code_locations:
        return None
    return {
        "root_cause_service": verdict.service,
        "evidence": verdict.signals[:5] or [f"failed workflow {run.workflow}"],
        "action": {
            "type": "investigate_further",
            "service": verdict.service,
            "to_version": None,
            "reason": f"CI run {run.run_id} failed: {verdict.reason}",
        },
        "cause_class": "code",
        "change_code": True,
        "code_locations": verdict.code_locations,
    }


def decide_pipeline_action(
    run: PipelineRun,
    log_text: str,
    known_services: set[str],
    *,
    max_attempts: int = MAX_ATTEMPTS,
) -> PipelineDecision:
    excerpt = excerpt_log(log_text)
    if run.conclusion != "failure":
        verdict = PipelineVerdict(kind=FailureKind.UNKNOWN, reason="run did not fail")
        return PipelineDecision(
            run_id=run.run_id,
            attempt=run.attempt,
            action=PipelineAction.SKIP,
            verdict=verdict,
            reason=f"run conclusion is {run.conclusion!r}, not failure",
            log_excerpt=excerpt,
        )

    verdict = classify_failure(run, log_text, known_services)
    if run.attempt >= max_attempts:
        return PipelineDecision(
            run_id=run.run_id,
            attempt=run.attempt,
            action=PipelineAction.ESCALATE,
            verdict=verdict,
            reason=f"reached max attempts ({run.attempt}/{max_attempts}): stop retrying",
            log_excerpt=excerpt,
        )

    if verdict.kind == FailureKind.FLAKY:
        return PipelineDecision(
            run_id=run.run_id,
            attempt=run.attempt,
            action=PipelineAction.RERUN,
            verdict=verdict,
            reason=(
                f"flaky failure on attempt {run.attempt}/{max_attempts}: "
                f"safe to re-run failed jobs ({', '.join(verdict.signals[:3])})"
            ),
            log_excerpt=excerpt,
        )

    if verdict.kind == FailureKind.REAL:
        fix_report = build_fix_report(run, verdict)
        if fix_report is not None:
            return PipelineDecision(
                run_id=run.run_id,
                attempt=run.attempt,
                action=PipelineAction.FIX_TRACK,
                verdict=verdict,
                reason=f"real failure: route {verdict.service} to the R6 fix track",
                log_excerpt=excerpt,
                fix_report=fix_report,
            )
        return PipelineDecision(
            run_id=run.run_id,
            attempt=run.attempt,
            action=PipelineAction.ESCALATE,
            verdict=verdict,
            reason=(
                "real failure, but no allowlisted service/source location found in logs: "
                "escalating to a human"
            ),
            log_excerpt=excerpt,
        )

    return PipelineDecision(
        run_id=run.run_id,
        attempt=run.attempt,
        action=PipelineAction.ESCALATE,
        verdict=verdict,
        reason="ambiguous pipeline failure: escalating to a human instead of blind retry",
        log_excerpt=excerpt,
    )


def handle_pipeline_failure(
    reader: PipelineReader,
    run_id: int,
    known_services: set[str],
    *,
    rerunner: PipelineRerunner | None = None,
    ledger=None,
    on_fix_needed: Callable[[PipelineDecision], None] | None = None,
    max_attempts: int = MAX_ATTEMPTS,
) -> PipelineDecision:
    """Read one run, classify it, and optionally re-run (at-most-once) or queue the fix track."""
    raw_run = reader.run(run_id)
    run = PipelineRun(**raw_run)
    log_text = reader.failed_log(run_id)
    decision = decide_pipeline_action(run, log_text, known_services, max_attempts=max_attempts)

    if decision.action == PipelineAction.RERUN and rerunner is not None:
        key = f"pipeline:{run.repo}:{run.run_id}:attempt:{run.attempt}"
        if ledger is not None:
            earlier = ledger.claim(key, {"type": "pipeline_rerun", "run_id": run.run_id})
            if earlier is not None:
                return decision.model_copy(
                    update={
                        "rerun_result": {
                            "status": "skipped",
                            "detail": f"already claimed at {earlier}",
                        }
                    }
                )
        try:
            result = rerunner.rerun_failed(run.run_id)
        except Exception as exc:  # noqa: BLE001
            if ledger is not None:
                ledger.finish(key, "failed", str(exc)[:300])
            return decision.model_copy(
                update={"rerun_result": {"status": "failed", "detail": str(exc)[:300]}}
            )
        if ledger is not None:
            ledger.finish(key, "done", f"rerun requested for attempt {run.attempt}")
        return decision.model_copy(update={"rerun_result": {"status": "done", **result}})

    if decision.action == PipelineAction.FIX_TRACK and on_fix_needed is not None:
        on_fix_needed(decision)

    return decision
