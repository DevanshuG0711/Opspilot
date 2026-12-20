"""R7c: build compact incident-memory entries and rank exact/vector matches.

Plain Python only: no database, no LLM, no network.
- `build_memory_entry` reads ONLY structured fields (never `Problem.sample`, log text, or
  free-form LLM prose), preventing persistent prompt injection across incidents.
- `rank_matches` always tries exact `Problem.key` overlap first, then vector similarity above
  `MIN_SCORE`, excluding the incident currently being investigated.
"""

import math
import re
from datetime import UTC, datetime

from app.domain.incidents import IncidentRecord
from app.domain.memory import MemoryEntry, MemoryMatch
from app.domain.problems import ProblemKind
from app.services.alerts import SAFE_ENDPOINT

# Only short plain identifiers may enter `summary_text`; attacker-controlled URLs/messages
# stay out so persistent prompt injection cannot travel through incident memory.
SAFE_SUMMARY_SIG = re.compile(r"^[A-Za-z0-9_.:/-]{1,80}$")

# Cosine similarity cut-off. Measured on 7 local resolved incidents (embed-small, 2026-12-20):
# matching queries scored >= 0.6145 (0.6401 config rollback, 0.7752 orders-only); unrelated
# queries scored <= 0.2537 (disk full 0.2537, DNS/TLS 0.1870). 0.50 sits cleanly in the gap.
MIN_SCORE = 0.50

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _norm_dt(dt: datetime | None) -> datetime:
    if dt is None:
        return _EPOCH
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _safe_keys(record: IncidentRecord) -> list[str]:
    source = record.paging or record.problems
    return sorted({t.problem.key for t in source})


def _safe_summary_keys(record: IncidentRecord) -> list[str]:
    source = record.paging or record.problems
    out = set()
    for t in source:
        p = t.problem
        sig = p.signature
        if (
            p.kind == ProblemKind.FAILED_REQUESTS and SAFE_ENDPOINT.match(sig)
        ) or SAFE_SUMMARY_SIG.match(sig):
            safe_sig = sig
        else:
            safe_sig = "<redacted>"
        out.add(f"{p.service}|{p.kind}|{safe_sig}")
    return sorted(out)


def _summary_text(
    *,
    services: list[str],
    problem_keys: list[str],
    root_cause_service: str | None,
    cause_class: str | None,
    change_code: bool | None,
    action_type: str | None,
    action_service: str | None,
    to_version: str | None,
    approved: bool | None,
    verified: bool | None,
    fix_loop_stage: str | None,
) -> str:
    parts = [
        f"services: {', '.join(services) or '-'}",
        f"problems: {', '.join(problem_keys) or '-'}",
        f"root cause: {root_cause_service or '-'}",
    ]
    if cause_class:
        parts.append(f"cause class: {cause_class}")
    if change_code is not None:
        parts.append(f"code change: {'yes' if change_code else 'no'}")
    if action_type:
        target = f" to {to_version}" if to_version else ""
        parts.append(f"action: {action_type} {action_service or '-'}{target}")
    if approved is not None:
        parts.append(f"approved: {'yes' if approved else 'no'}")
    if verified is not None:
        parts.append(f"verified: {'yes' if verified else 'no'}")
    if fix_loop_stage:
        parts.append(f"fix loop: {fix_loop_stage}")
    return "; ".join(parts)


def build_memory_entry(
    record: IncidentRecord,
    inv: dict | None,
    execution_row: dict | None = None,
) -> MemoryEntry | None:
    """Build a structured MemoryEntry from an investigated incident, or None if no report."""
    report = (inv or {}).get("report")
    if not report:
        return None
    action = report.get("action") or {}
    approval = (inv or {}).get("approval") or {}
    execution = (inv or {}).get("execution") or {}
    keys = _safe_keys(record)
    summary_keys = _safe_summary_keys(record)
    root = report.get("root_cause_service")
    cause_class = report.get("cause_class")
    change_code = report.get("change_code")
    action_type = action.get("type")
    action_service = action.get("service")
    to_version = action.get("to_version")
    approved = approval.get("approved") if "approved" in approval else None
    verified = execution.get("verified") if "verified" in execution else None
    if verified is None and (execution_row or {}).get("status") == "failed":
        verified = False
    fix_loop_stage = (record.fix_loop or {}).get("stage")
    summary = _summary_text(
        services=list(record.services),
        problem_keys=summary_keys,
        root_cause_service=root,
        cause_class=cause_class,
        change_code=change_code,
        action_type=action_type,
        action_service=action_service,
        to_version=to_version,
        approved=approved,
        verified=verified,
        fix_loop_stage=fix_loop_stage,
    )
    return MemoryEntry(
        incident_id=record.id,
        problem_keys=keys,
        services=list(record.services),
        root_cause_service=root,
        cause_class=cause_class,
        change_code=change_code,
        action_type=action_type,
        action_service=action_service,
        to_version=to_version,
        approved=approved,
        verified=verified,
        fix_loop_stage=fix_loop_stage,
        summary_text=summary,
        resolved_at=record.resolved_at,
    )


def cosine_similarity(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def rank_matches(
    candidates: list[tuple[MemoryEntry, list[float] | None]],
    problem_keys: list[str],
    query_embedding: list[float] | None = None,
    *,
    exclude_id: str | None = None,
    k: int = 3,
    min_score: float = MIN_SCORE,
) -> list[MemoryMatch]:
    """Return up to k past incidents: exact Problem.key matches first, then vector >= min_score."""
    if k <= 0:
        return []
    wanted = set(problem_keys)
    exact: list[tuple[tuple, MemoryMatch]] = []
    seen: set[str] = set()
    remaining: list[tuple[MemoryEntry, list[float] | None]] = []

    for entry, embedding in candidates:
        if entry.incident_id == exclude_id or entry.incident_id in seen:
            continue
        overlap = len(wanted & set(entry.problem_keys)) if wanted else 0
        if overlap:
            rank = (entry.verified is True, overlap, _norm_dt(entry.resolved_at))
            exact.append((rank, MemoryMatch(entry=entry, match="exact", score=1.0)))
            seen.add(entry.incident_id)
        else:
            remaining.append((entry, embedding))

    exact.sort(key=lambda item: item[0], reverse=True)
    out = [m for _, m in exact[:k]]
    if len(out) >= k or not query_embedding:
        return out

    vector: list[tuple[tuple, MemoryMatch]] = []
    for entry, embedding in remaining:
        score = cosine_similarity(query_embedding, embedding)
        if score >= min_score:
            rank = (score, entry.verified is True, _norm_dt(entry.resolved_at))
            vector.append((rank, MemoryMatch(entry=entry, match="vector", score=round(score, 4))))
    vector.sort(key=lambda item: item[0], reverse=True)
    out.extend(m for _, m in vector[: k - len(out)])
    return out
