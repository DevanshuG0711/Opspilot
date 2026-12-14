"""Incident grouping (R2b): turn triaged problems into incidents. Plain rules: no LLM, no I/O.

Rule: problems on services that call each other are one story (orders fails BECAUSE payments
fails). A story becomes an incident only if users felt some part of it (at least one PAGE);
its watched problems ride along as evidence. Watch-only stories make no incident.
"""

from collections import defaultdict

from app.domain.incidents import Incident
from app.domain.problems import Decision, Triaged


def group_incidents(triaged: list[Triaged], calls: list[tuple[str, str]]) -> list[Incident]:
    by_service: dict[str, list[Triaged]] = defaultdict(list)
    for t in triaged:
        by_service[t.problem.service].append(t)

    # links only between services that have problems now: a healthy service in between
    # does not join two separate failures into one story
    links: dict[str, set[str]] = defaultdict(set)
    for caller, callee in calls:
        if caller in by_service and callee in by_service and caller != callee:
            links[caller].add(callee)
            links[callee].add(caller)

    incidents, done = [], set()
    for first in sorted(by_service):
        if first in done:
            continue
        group, todo = set(), [first]  # walk the links: everything connected to `first`
        while todo:
            service = todo.pop()
            if service not in group:
                group.add(service)
                todo.extend(links[service] - group)
        done |= group

        items = [t for s in sorted(group) for t in by_service[s]]
        if not any(t.decision == Decision.PAGE for t in items):
            continue  # nobody felt it: watch only, no incident
        items.sort(key=lambda t: t.decision != Decision.PAGE)  # paging first, order kept
        incidents.append(
            Incident(
                services=sorted(group),
                problems=items,
                first_seen=min(t.problem.first_seen for t in items),
                last_seen=max(t.problem.last_seen for t in items),
            )
        )
    return incidents
