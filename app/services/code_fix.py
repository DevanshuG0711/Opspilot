"""R6e: wires the code-fix graph and builds the pull request from checked fields only.

The PR title and body are read by reviewers on GitHub, so like the email they are built from
values we check: the incident id (pattern), the service (allowlist), versions (pattern), the
cause class (enum), file paths (`allowed_path`), numbers and the approver's username (pattern).
No LLM text: the diff and the new test ARE the explanation, and OpsPilot's own reasoning is on
its page. Opening the PR is claimed in the ledger BEFORE it happens: at most once per incident.
"""

import re

from app.agents.fix_flow import FixState, build_fix_graph
from app.agents.fixer import FixResult, make_fixer
from app.agents.reproduce import ReproResult, make_reproducer, release
from app.domain.actions import CauseClass
from app.domain.code import VERSION, allowed_path
from app.domain.fixes import Edit, apply_edits, changed_lines
from app.tools.interfaces import CodeReader, PullRequests, Sandbox, TelemetryReader

INCIDENT = re.compile(r"^inc-\d{8}-\d{4}-[0-9a-f]{4}$")
USERNAME = re.compile(r"^[a-z0-9._-]{3,32}$")
CLASSES = {c.value for c in CauseClass}


def repro_test_path(incident_id: str) -> str:
    return f"tests/test_opspilot_{incident_id.replace('-', '_')}.py"


def pr_files(code: CodeReader, incident_id: str, repro: dict, fix: dict) -> dict[str, str]:
    """Changed source files (full new text) + the reproducing test under its own name."""
    files = release(code, fix["service"], fix["version"])
    fixed = apply_edits(files, [Edit(**e) for e in fix["edits"]])
    changed = {path: text for path, text in fixed.items() if files.get(path) != text}
    return changed | {repro_test_path(incident_id): repro["test"]}


def pr_text(state: FixState, files: dict[str, str], known: set[str]) -> tuple[str, str]:
    incident, fix, repro = state["incident_id"], state["fix"], state["repro"]
    approval, report = state["approval"], state["report"]
    if not INCIDENT.match(incident) or fix["service"] not in known:
        raise ValueError("unexpected incident id or service")
    if not VERSION.match(fix["version"]) or not all(allowed_path(p) for p in files):
        raise ValueError("unexpected version or file path")
    cause = report.get("cause_class")
    cause = cause if cause in CLASSES else "unknown"
    by = approval["by"] if USERNAME.match(approval["by"]) else "an approver"
    previous = repro.get("previous") if VERSION.match(repro.get("previous") or "") else None
    added, removed = changed_lines(fix["diff"])
    passed = int(fix["run"]["passed"]) if fix.get("run") else 0
    test = repro_test_path(incident)
    title = f"Fix {fix['service']} {fix['version']} ({cause}), OpsPilot incident {incident}"
    before = f" and passes on `{previous}`" if repro.get("regression") and previous else ""
    body = "\n".join(
        [
            f"OpsPilot incident: `{incident}`",
            f"Service: `{fix['service']}`, running release `{fix['version']}`",
            f"Cause class (OpsPilot): `{cause}`",
            "Changed files: " + ", ".join(f"`{p}`" for p in sorted(files) if p != test),
            f"Changed lines: +{len(added)} -{len(removed)}",
            (
                f"Reproducing test: `{test}` fails on `{fix['version']}`{before}, "
                "and passes with this change."
            ),
            (
                f"Sandbox run (no network, no secrets): {passed} tests passed "
                "(the new test and every existing test)."
            ),
            f"Approved by `{by}` ({approval.get('decision', 'accept')}).",
            "",
            "OpsPilot never merges. Review the diff and the new test before merging.",
        ]
    )
    return title, body


def make_open_pr(prs: PullRequests, ledger, code: CodeReader, known: set[str]):
    def open_pr(state: FixState) -> dict:
        key = f"{state['incident_id']}:pull_request"
        files = pr_files(code, state["incident_id"], state["repro"], state["fix"])
        title, body = pr_text(state, files, known)
        earlier = ledger.claim(key, {"type": "pull_request", "files": sorted(files)})
        if earlier is not None:  # a retry after a crash: never open a second PR
            return {"status": "skipped", "detail": f"already started at {earlier}"}
        try:
            pr = prs.open(
                branch=f"opspilot/{state['incident_id']}",
                service=state["fix"]["service"],
                version=state["fix"]["version"],
                files=files,
                title=title,
                body=body,
                draft=state["approval"].get("decision") == "review_accept",
            )
        except (RuntimeError, ValueError, OSError) as exc:  # recorded, never retried blindly
            ledger.finish(key, "failed", str(exc)[:300])
            return {"status": "failed", "detail": str(exc)[:300]}
        ledger.finish(key, "done", pr["url"] or f"#{pr['number']}")
        return {"status": "done", **pr}

    return open_pr


def build_fix_flow(
    model,
    code: CodeReader,
    sandbox: Sandbox,
    telemetry: TelemetryReader,
    known: set[str],
    *,
    checkpointer,
    prs: PullRequests | None = None,
    ledger=None,
):
    """prs=None: the graph still reproduces, fixes and asks, but an accept opens nothing."""
    reproducer = make_reproducer(model, code, sandbox, known)
    fixer = make_fixer(model, code, sandbox)

    def reproduce(report: dict) -> ReproResult:
        return reproducer(report, telemetry)

    def fix(report: dict, repro: ReproResult) -> FixResult:
        return fixer(report, repro)

    open_pr = make_open_pr(prs, ledger, code, known) if prs and ledger else None
    return build_fix_graph(reproduce, fix, open_pr, checkpointer)
