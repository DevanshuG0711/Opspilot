"""Incidents (R2b): group triaged problems into incidents, then track them across watch
cycles (dedup + resolve). Plain rules, no LLM; only track() touches storage, via IncidentStore.

Rule: a service joins an incident only when its OWN requests are failing (it pages). Paging
services that call each other are one story (orders fails BECAUSE payments fails). Watched
problems of those services ride along as evidence. A service with only watched problems never
joins: the live triage check caught payments' start-up noise pulling it into an unrelated
sign-in incident on orders (which a later real payments outage would then merge into).
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.domain.incidents import Incident, IncidentRecord, IncidentStatus
from app.domain.problems import Decision, Triaged
from app.persistence.incidents import IncidentStore

QUIET = timedelta(minutes=15)  # no failure for this long -> the incident is resolved


def group_incidents(triaged: list[Triaged], calls: list[tuple[str, str]]) -> list[Incident]:
    paging = {t.problem.service for t in triaged if t.decision == Decision.PAGE}
    by_service: dict[str, list[Triaged]] = defaultdict(list)
    for t in triaged:
        if t.problem.service in paging:
            by_service[t.problem.service].append(t)

    # links only between paging services: a healthy or merely noisy service in between does
    # not join two separate failures into one story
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


@dataclass
class Tracked:
    """What changed in one watch cycle."""

    new: list[IncidentRecord] = field(default_factory=list)  # investigate these (only these)
    updated: list[IncidentRecord] = field(default_factory=list)  # already known: no new work
    resolved: list[IncidentRecord] = field(default_factory=list)


def new_id(now: datetime) -> str:
    return f"inc-{now:%Y%m%d-%H%M}-{uuid.uuid4().hex[:4]}"


def track(store: IncidentStore, incidents: list[Incident], now: datetime) -> Tracked:
    """Dedup (R2b): an incident that shares a service with an OPEN one is the same incident:
    update it, never open a second one (no second investigation, no second email).
    Open incidents with no failure for QUIET are resolved; if the failure comes back after
    that, it is a new incident. "Quiet" is judged by failure times, not by watch cycles: a
    failure that starts QUIET after an open incident's last one does not join it, even if no
    cycle ran in between to resolve it (e.g. the watcher was stopped)."""
    result = Tracked()
    open_now = store.open_incidents()
    for incident in incidents:
        match = next(
            (
                r
                for r in open_now
                if set(r.services) & set(incident.services)
                and incident.first_seen - r.last_seen < QUIET  # still the same outage
            ),
            None,
        )
        if match is None:
            record = IncidentRecord(**incident.model_dump(), id=new_id(now), opened_at=now)
            open_now.append(record)
            result.new.append(record)
        else:
            record = match.model_copy(
                update={
                    "services": sorted(set(match.services) | set(incident.services)),
                    "problems": incident.problems,  # the latest picture
                    "first_seen": min(match.first_seen, incident.first_seen),
                    "last_seen": max(match.last_seen, incident.last_seen),
                }
            )
            open_now[open_now.index(match)] = record
            if match in result.new:  # opened earlier in this same cycle: still new
                result.new[result.new.index(match)] = record
            else:
                result.updated.append(record)
        store.save(record)

    seen = {r.id for r in result.new + result.updated}
    for record in open_now:
        if record.id not in seen and now - record.last_seen >= QUIET:
            done = record.model_copy(update={"status": IncidentStatus.RESOLVED, "resolved_at": now})
            store.save(done)
            result.resolved.append(done)
    return result
