"""Email about an incident (R3d): one per incident, sent after its investigation.

Built ONLY from checked, structured fields: the incident id, allowlisted service names, numbers,
an action type from the fixed list and a version that looks like a version. Never log text and
never the LLM's prose: an inbox is where a planted link or "urgent: run this" would be believed.
The full report lives behind the link, on the signed-in page.
"""

import re
from html import escape
from typing import Protocol

from app.domain.actions import ActionType, CauseClass
from app.domain.incidents import IncidentRecord
from app.services.alerts import symptoms

SAFE_ID = re.compile(r"^inc-\d{8}-\d{4}-[0-9a-f]{4}$")
SAFE_VERSION = re.compile(r"^v?\d+(\.\d+){0,3}$")
ACTIONS = {t.value for t in ActionType}
CLASSES = {c.value for c in CauseClass}
GATE = {
    "needs_approval": "waiting for an approver",
    "no_action": "no write action proposed",
    "blocked": "blocked by the safety gate: a human has to look",
}


class Notifier(Protocol):
    def send(self, message: dict) -> None: ...


def proposed_action(investigation: dict | None, known_services: set[str]) -> str | None:
    report = (investigation or {}).get("report")
    if not report:
        return None
    action = report["action"]
    if action.get("type") not in ACTIONS or action.get("service") not in known_services:
        return "see the page"  # never paste an unexpected value into an email
    version = action.get("to_version") or ""
    to = f" to {version}" if SAFE_VERSION.match(version) else ""
    return f"{action['type']} {action['service']}{to}"


def code_lines(report: dict) -> list[str]:
    """R5: what kind of fault, and whether code must change. Only the class from the fixed list,
    a yes/no and a count: file names (config.py looks like a web address to a mail app) and the
    reasons (LLM text) stay on the page."""
    cause = report.get("cause_class")
    if cause not in CLASSES or cause == "unknown":
        return []
    lines = [f"Cause class: {cause}"]
    if isinstance(report.get("change_code"), bool):
        lines.append(f"Code must change: {'yes' if report['change_code'] else 'no'}")
    locations = report.get("code_locations")
    if isinstance(locations, list) and locations:
        lines.append(f"Code locations: {min(len(locations), 99)}, listed on the page")
    return lines


def build_email(
    record: IncidentRecord, investigation: dict | None, base_url: str, known_services: set[str]
) -> dict:
    if not SAFE_ID.match(record.id):
        raise ValueError("unexpected incident id")
    services = [s for s in record.services if s in known_services]
    link = f"{base_url.rstrip('/')}/#{record.id}"
    action = proposed_action(investigation, known_services)
    waiting = bool(investigation and investigation["waiting_for_approval"])
    gate = ((investigation or {}).get("decision") or {}).get("status")

    lines = [
        f"OpsPilot opened incident {record.id} at {record.opened_at:%Y-%m-%d %H:%M} UTC.",
        f"Services: {', '.join(services) or 'unknown'}",
        "",
        "What users felt:",
        *[f"- {line}" for line in symptoms(record, known_services)],
        "",
    ]
    if action is None:
        lines.append("The investigation did not finish: open the page and look yourself.")
    else:
        report = investigation["report"]
        root = report["root_cause_service"]
        lines += [
            f"Root cause (OpsPilot): {root if root in known_services else 'see the page'}",
            f"Proposed action: {action}",
            f"Safety gate: {GATE.get(gate, 'see the page')}",
            *code_lines(report),
        ]
    lines += ["", f"Open the report: {link}", "Only signed-in approvers can approve, on the page."]

    if waiting:
        subject = f"[OpsPilot] Approval needed: {action} ({record.id})"
    else:
        subject = f"[OpsPilot] Incident {record.id}: {', '.join(services) or 'unknown service'}"
    return {
        "incident_id": record.id,
        "subject": subject,
        "text": "\n".join(lines),
        # mail apps show the body as HTML, where plain line breaks vanish: each line is escaped
        # (nothing in it can become a tag or a link) and joined with <br>
        "html": "<br>".join(escape(line) for line in lines),
        "link": link,
    }


def build_fix_email(
    record: IncidentRecord, fix_state: dict, base_url: str, known: set[str]
) -> dict:
    """R6e: "a code fix is ready for review". Numbers and checked names only, like build_email:
    no paths (they look like web addresses), no diff, no LLM text. The diff is on the page."""
    if not SAFE_ID.match(record.id):
        raise ValueError("unexpected incident id")
    fix = fix_state.get("fix") or {}
    service = fix.get("service") if fix.get("service") in known else "unknown service"
    version = fix.get("version") if SAFE_VERSION.match(fix.get("version") or "") else "?"
    diff = fix.get("diff") or []
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
    files = sum(1 for line in diff if line.startswith("+++"))
    passed = int((fix.get("run") or {}).get("passed") or 0)
    link = f"{base_url.rstrip('/')}/#{record.id}"
    lines = [
        f"OpsPilot wrote a code fix for incident {record.id}.",
        f"Service: {service}, running release {version}",
        f"Change: {files} file(s), +{added} -{removed} lines",
        (
            f"Tests in the sandbox: {passed} passed (a new test that reproduces the problem, and "
            "every existing test)"
        ),
        "",
        f"Review the diff and the test: {link}",
        "Accept opens a pull request (never merged by OpsPilot). Only approvers can decide.",
    ]
    return {
        "incident_id": record.id,
        "subject": f"[OpsPilot] Code fix ready for review: {service} ({record.id})",
        "text": "\n".join(lines),
        "html": "<br>".join(escape(line) for line in lines),
        "link": link,
    }
