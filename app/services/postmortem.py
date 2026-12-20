"""R7b: build incident postmortems from saved records and render them to Markdown.

Plain Python only: no LLM, no database, no network. Facts are extracted directly from
`IncidentRecord`, the saved investigation state, the optional code-fix state and the execution
ledger. An optional `writer` callback may add a `PostmortemNarrative` from those facts, kept
in its own field and clearly marked as AI-generated in both JSON and Markdown.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from app.domain.incidents import IncidentRecord
from app.domain.postmortem import (
    Postmortem,
    PostmortemFacts,
    PostmortemNarrative,
    TimelineEvent,
)

AI_NOTE = "AI-generated from the facts above. Verify against the Facts section before sharing."
FACTS_ONLY_NOTE = "Facts only (no LLM explanation generated)."

Writer = Callable[[PostmortemFacts], PostmortemNarrative]


def _parse_dt(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _minutes(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    delta = (end - start).total_seconds()
    return round(delta / 60, 1) if delta >= 0 else None


def _short(text: object, limit: int = 240) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 3] + "..."


def _cell(text: object) -> str:
    """Keep Markdown table cells on one line and safe from stray pipes."""
    return " ".join(str(text if text is not None else "-").split()).replace("|", "\\|")


def _fmt_dt(dt: datetime | None) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC") if dt else "-"


def _fmt_min(value: float | None) -> str:
    return f"{value:.1f} min" if value is not None else "-"


def _paging_facts(record: IncidentRecord) -> tuple[list[dict], list[dict]]:
    problems, guards = [], []
    seen_guards: set[tuple] = set()
    for t in record.paging:
        p = t.problem
        problems.append(
            {
                "service": p.service,
                "kind": str(p.kind),
                "signature": p.signature,
                "count": p.count,
                "total": p.total,
                "server_errors": p.server_errors,
                "codes": list(p.codes),
                "reason": t.reason,
            }
        )
        if t.deploy is not None:
            d = t.deploy
            key = (d.service, d.version, d.endpoint_service, d.endpoint, d.deployed_at)
            if key not in seen_guards:
                seen_guards.add(key)
                guards.append(
                    {
                        "service": d.service,
                        "version": d.version,
                        "previous_version": d.previous_version,
                        "deployed_at": d.deployed_at.isoformat(),
                        "endpoint_service": d.endpoint_service,
                        "endpoint": d.endpoint,
                        "before_rate": round(d.before.rate, 4),
                        "before_errors": d.before.server_errors,
                        "before_total": d.before.total,
                        "after_rate": round(d.after.rate, 4),
                        "after_errors": d.after.server_errors,
                        "after_total": d.after.total,
                    }
                )
    return problems, guards


def _code_fix_facts(fix: dict | None) -> dict | None:
    if not fix:
        return None
    repro = fix.get("repro") or {}
    applied = fix.get("fix") or {}
    run = applied.get("run") or {}
    approval = fix.get("approval") or None
    pr = fix.get("pull_request") or None
    if not any([repro, applied, approval, pr]):
        return None
    return {
        "service": applied.get("service") or repro.get("service"),
        "version": applied.get("version") or repro.get("version"),
        "repro_accepted": bool(repro.get("accepted")),
        "fix_accepted": bool(applied.get("accepted")),
        "tests_passed": run.get("passed"),
        "approval": (
            {
                "approved": bool(approval.get("approved")),
                "decision": approval.get("decision"),
                "by": approval.get("by"),
                "at": approval.get("at"),
            }
            if approval
            else None
        ),
        "pull_request": (
            {
                "status": pr.get("status"),
                "number": pr.get("number"),
                "draft": pr.get("draft"),
                "url": pr.get("url"),
                "detail": pr.get("detail"),
            }
            if pr
            else None
        ),
    }


def _timeline(
    record: IncidentRecord,
    guards: list[dict],
    approval: dict | None,
    exec_started: datetime | None,
    exec_finished: datetime | None,
    execution: dict | None,
    code_fix: dict | None,
    fix_loop: dict | None,
) -> list[TimelineEvent]:
    events: list[TimelineEvent] = []
    for g in guards:
        at = _parse_dt(g["deployed_at"])
        if at:
            detail = (
                f"{g['service']} {g['version']} deployed; "
                f"{g['endpoint_service']} {g['endpoint']} 5xx "
                f"{g['before_rate']:.1%} -> {g['after_rate']:.1%} "
                f"({g['after_errors']} of {g['after_total']})"
            )
            events.append(
                TimelineEvent(at=at, source="deploy_guard", label="Deploy", detail=detail)
            )
    events.append(
        TimelineEvent(
            at=_parse_dt(record.first_seen) or record.first_seen,
            source="telemetry",
            label="First failure seen",
            detail=", ".join(record.services),
        )
    )
    events.append(
        TimelineEvent(
            at=_parse_dt(record.opened_at) or record.opened_at,
            source="incident",
            label="Incident opened",
            detail=record.id,
        )
    )
    if approval and (at := _parse_dt(approval.get("at"))):
        verdict = "Approved" if approval.get("approved") else "Rejected"
        by = approval.get("by") or "unknown"
        comment = _short(approval.get("comment"), 120)
        detail = f"by {by}" + (f" ({comment})" if comment else "")
        events.append(
            TimelineEvent(at=at, source="approval", label=f"{verdict} ops action", detail=detail)
        )
    if exec_started:
        events.append(
            TimelineEvent(
                at=exec_started,
                source="execution",
                label="Action started",
                detail=_short((execution or {}).get("detail"), 160),
            )
        )
    if exec_finished:
        status = (execution or {}).get("status") or "finished"
        verified = (execution or {}).get("verified")
        extra = f", verified={verified}" if verified is not None else ""
        events.append(
            TimelineEvent(
                at=exec_finished,
                source="execution",
                label=f"Action {status}",
                detail=_short(
                    (execution or {}).get("verification") or (execution or {}).get("detail"), 160
                )
                + extra,
            )
        )
    if code_fix and code_fix.get("approval"):
        fap = code_fix["approval"]
        if at := _parse_dt(fap.get("at")):
            label = f"Code fix {fap.get('decision') or ('accepted' if fap.get('approved') else 'rejected')}"
            pr = code_fix.get("pull_request") or {}
            extra = f", PR #{pr['number']}" if pr.get("number") else ""
            events.append(
                TimelineEvent(
                    at=at,
                    source="code_fix",
                    label=label,
                    detail=f"by {fap.get('by') or 'unknown'}{extra}",
                )
            )
    if fix_loop and (at := _parse_dt(fix_loop.get("deployed_at"))):
        events.append(
            TimelineEvent(
                at=at,
                source="fix_loop",
                label="Fixed release deployed",
                detail=f"{fix_loop.get('fixed_version') or '-'} ({fix_loop.get('stage') or '-'})",
            )
        )
    if record.resolved_at and (at := _parse_dt(record.resolved_at)):
        events.append(
            TimelineEvent(
                at=at,
                source="incident",
                label="Incident resolved",
                detail=f"last failure {_fmt_dt(_parse_dt(record.last_seen))}",
            )
        )
    return sorted(events, key=lambda e: e.at)


def build_facts(
    record: IncidentRecord,
    inv: dict | None = None,
    fix: dict | None = None,
    execution_row: dict | None = None,
) -> PostmortemFacts:
    """Build strictly factual postmortem data from saved records."""
    inv = inv or {}
    report = inv.get("report") or {}
    approval = inv.get("approval") or None
    execution = inv.get("execution") or None
    gate = inv.get("decision") or None
    first_seen = _parse_dt(record.first_seen)
    last_seen = _parse_dt(record.last_seen)
    opened_at = _parse_dt(record.opened_at)
    resolved_at = _parse_dt(record.resolved_at)
    exec_started = _parse_dt((execution_row or {}).get("started_at"))
    exec_finished = _parse_dt((execution_row or {}).get("finished_at"))
    approval_at = _parse_dt((approval or {}).get("at"))
    problems, guards = _paging_facts(record)
    code_fix = _code_fix_facts(fix)
    timeline = _timeline(
        record, guards, approval, exec_started, exec_finished, execution, code_fix, record.fix_loop
    )
    return PostmortemFacts(
        incident_id=record.id,
        status=str(record.status),
        services=list(record.services),
        first_seen=first_seen,
        last_seen=last_seen,
        opened_at=opened_at,
        resolved_at=resolved_at,
        duration_minutes=_minutes(first_seen, resolved_at),
        time_to_detect_minutes=_minutes(first_seen, opened_at),
        time_to_approval_minutes=_minutes(opened_at, approval_at),
        time_to_recovery_minutes=_minutes(first_seen, exec_finished),
        paging_problems=problems,
        deploy_guard=guards,
        root_cause_service=report.get("root_cause_service"),
        cause_class=report.get("cause_class"),
        change_code=report.get("change_code"),
        code_locations=list(report.get("code_locations") or []),
        evidence=list(report.get("evidence") or []),
        action=report.get("action"),
        gate=gate,
        approval=approval,
        execution=execution,
        execution_started_at=exec_started,
        execution_finished_at=exec_finished,
        code_fix=code_fix,
        fix_loop=record.fix_loop,
        timeline=timeline,
    )


def build_postmortem(
    record: IncidentRecord,
    inv: dict | None = None,
    fix: dict | None = None,
    execution_row: dict | None = None,
    *,
    writer: Writer | None = None,
    model_name: str | None = None,
    now: datetime | None = None,
) -> Postmortem:
    """Assemble a postmortem: facts from records, plus an optional AI-generated explanation."""
    facts = build_facts(record, inv, fix, execution_row)
    narrative = writer(facts) if writer is not None else None
    if narrative is not None:
        narrative = narrative.model_copy(update={"follow_ups": narrative.follow_ups[:5]})
    return Postmortem(
        incident_id=record.id,
        generated_at=now or datetime.now(UTC),
        facts=facts,
        narrative=narrative,
        narrative_model=model_name if narrative is not None else None,
        narrative_note=AI_NOTE if narrative is not None else FACTS_ONLY_NOTE,
    )


def render_markdown(pm: Postmortem) -> str:
    """Render a postmortem with Facts and AI-generated Explanation clearly separated."""
    f = pm.facts
    lines = [
        f"# Postmortem: {f.incident_id}",
        "",
        f"Generated: {_fmt_dt(pm.generated_at)}",
        "",
        "## Facts (from OpsPilot records)",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Incident | {_cell(f.incident_id)} |",
        f"| Status | {_cell(f.status)} |",
        f"| Services | {_cell(', '.join(f.services))} |",
        f"| First failure | {_fmt_dt(f.first_seen)} |",
        f"| Opened | {_fmt_dt(f.opened_at)} |",
        f"| Last failure | {_fmt_dt(f.last_seen)} |",
        f"| Resolved | {_fmt_dt(f.resolved_at)} |",
        f"| Time to detect | {_fmt_min(f.time_to_detect_minutes)} |",
        f"| Time to approval | {_fmt_min(f.time_to_approval_minutes)} |",
        f"| Time to recovery | {_fmt_min(f.time_to_recovery_minutes)} |",
        f"| Total duration | {_fmt_min(f.duration_minutes)} |",
        "",
    ]

    if f.paging_problems:
        lines += ["### Impact", ""]
        for p in f.paging_problems:
            counts = (
                f" ({p['server_errors']} of {p['total']} 5xx)"
                if p.get("server_errors") is not None and p.get("total")
                else f" (count {p['count']})"
            )
            lines.append(f"- `{p['service']}` `{p['signature']}`{counts} — {p['reason']}")
        lines.append("")

    if f.deploy_guard:
        lines += ["### Deploy guard", ""]
        for g in f.deploy_guard:
            lines.append(
                f"- `{g['service']}` `{g['version']}` deployed {_fmt_dt(_parse_dt(g['deployed_at']))}: "
                f"`{g['endpoint_service']}` `{g['endpoint']}` 5xx "
                f"{g['before_rate']:.1%} -> {g['after_rate']:.1%} "
                f"({g['after_errors']} of {g['after_total']})"
            )
        lines.append("")

    lines += ["### Root cause & action", ""]
    lines.append(f"- **Root cause service:** {f.root_cause_service or '-'}")
    if f.cause_class:
        change = "yes" if f.change_code is True else ("no" if f.change_code is False else "-")
        lines.append(f"- **Cause class:** {f.cause_class} (code must change: {change})")
    if f.code_locations:
        for loc in f.code_locations:
            lines.append(
                f"- **Code location:** `{loc.get('service')} {loc.get('file')}:{loc.get('line')}`"
                + (f" — {loc.get('reason')}" if loc.get("reason") else "")
            )
    if f.action:
        to_ver = f" to {f.action['to_version']}" if f.action.get("to_version") else ""
        lines.append(
            f"- **Proposed action:** `{f.action.get('type')} {f.action.get('service')}{to_ver}`"
        )
        if f.action.get("reason"):
            lines.append(f"- **Action reason:** {f.action['reason']}")
    if f.gate:
        reasons = "; ".join(f.gate.get("reasons") or [])
        lines.append(
            f"- **Safety gate:** {f.gate.get('status')}" + (f" ({reasons})" if reasons else "")
        )
    if f.approval:
        verdict = "approved" if f.approval.get("approved") else "rejected"
        lines.append(
            f"- **Approval:** {verdict} by `{f.approval.get('by')}` at "
            f"{_fmt_dt(_parse_dt(f.approval.get('at')))}"
        )
    if f.execution:
        lines.append(
            f"- **Execution:** {f.execution.get('status')} — {f.execution.get('detail') or '-'}"
            f" (verified: {f.execution.get('verified')}, check: {f.execution.get('verification') or '-'})"
        )
    if f.evidence:
        lines += ["", "**Evidence quoted in report:**", ""]
        for item in f.evidence:
            lines.append(f"- {item}")
    lines.append("")

    if f.code_fix or f.fix_loop:
        lines += ["### Code fix & follow-up", ""]
        if f.code_fix:
            cf = f.code_fix
            lines.append(
                f"- **Reproduced:** {'yes' if cf['repro_accepted'] else 'no'} | "
                f"**Fix accepted:** {'yes' if cf['fix_accepted'] else 'no'}"
                + (
                    f" | **Tests passed:** {cf['tests_passed']}"
                    if cf.get("tests_passed") is not None
                    else ""
                )
            )
            pr = cf.get("pull_request")
            if pr and pr.get("number"):
                draft = " (draft)" if pr.get("draft") else ""
                lines.append(
                    f"- **Pull request:** #{pr['number']}{draft} {pr.get('url') or ''}".rstrip()
                )
        if f.fix_loop:
            lines.append(
                f"- **Fix loop:** {f.fix_loop.get('stage')} — {f.fix_loop.get('detail') or '-'}"
            )
        lines.append("")

    lines += [
        "### Timeline",
        "",
        "| Time (UTC) | Source | Event | Detail |",
        "| --- | --- | --- | --- |",
    ]
    for e in f.timeline:
        lines.append(
            f"| {_fmt_dt(e.at)} | {_cell(e.source)} | {_cell(e.label)} | {_cell(e.detail)} |"
        )
    lines.append("")

    lines += ["## Explanation (AI-generated)", ""]
    if pm.narrative is None:
        lines.append(f"> {pm.narrative_note}")
        return "\n".join(lines) + "\n"

    model_info = f" (model: `{pm.narrative_model}`)" if pm.narrative_model else ""
    lines += [
        f"> {pm.narrative_note}{model_info}",
        "",
        "### Summary",
        pm.narrative.summary,
        "",
        "### What happened",
        pm.narrative.what_happened,
        "",
        "### Why it happened",
        pm.narrative.why_it_happened,
        "",
        "### How it was fixed",
        pm.narrative.how_it_was_fixed,
    ]
    if pm.narrative.follow_ups:
        lines += ["", "### Follow-ups"]
        for item in pm.narrative.follow_ups:
            lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)
