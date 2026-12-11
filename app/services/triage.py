"""Triage (R2b): which problems are worth waking a human for? Plain rules: no LLM, no I/O.

The SRE rule: page on what users feel (symptoms), not on every error (causes). Users feel server
errors (5xx) on their requests. Exceptions and error logs alone are only watched: they often hurt
nobody (like the SDK's start-up IMDS timeout); inside an incident they become its evidence.
"""

from app.domain.problems import Decision, Problem, ProblemKind, Triaged

MIN_SERVER_ERRORS = 5  # fewer is a blip, not an incident
MIN_ERROR_RATE = 0.05  # and at least 5 % of that endpoint's requests got a server error


def triage_problem(p: Problem) -> Triaged:
    def watch(reason: str) -> Triaged:
        return Triaged(problem=p, decision=Decision.WATCH, reason=reason)

    if p.kind != ProblemKind.FAILED_REQUESTS:
        return watch(f"{p.kind.replace('_', ' ')} alone: no user request failed because of it here")
    errors = p.server_errors or 0
    if errors == 0:
        return watch(f"client errors only ({', '.join(p.codes)}): the callers sent bad requests")
    rate = errors / p.total if p.total else 1.0
    summary = f"{errors} of {p.total} requests to {p.signature} got a server error ({rate:.0%})"
    if errors < MIN_SERVER_ERRORS or rate < MIN_ERROR_RATE:
        return watch(
            f"{summary}: too small to page (needs {MIN_SERVER_ERRORS}+ and {MIN_ERROR_RATE:.0%}+)"
        )
    return Triaged(problem=p, decision=Decision.PAGE, reason=f"users felt it: {summary}")


def triage(problems: list[Problem]) -> list[Triaged]:
    return [triage_problem(p) for p in problems]
