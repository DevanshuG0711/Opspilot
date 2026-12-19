"""R4c: OpsPilot acts on Azure Container Apps, behind the same ActionExecutor interface as the
local platform. Every change to an app (new image, new environment variable) makes a new
REVISION, and Azure keeps the old ones. That gives us two things:

  deploy history  = the revisions in time order (a deploy = the version changed)
  rollback        = copy the containers of an earlier revision that ran the wanted version
                    back onto the app (a new revision with the old code/config; scale untouched)
  restart         = restart the revision that serves traffic now

A service's version is its SERVICE_VERSION variable (the image tag when it has none). Whoever
deploys may add DEPLOY_SUMMARY and DEPLOYED_BY; OpsPilot writes them on its own rollbacks, so
the deploy history also shows what OpsPilot did. The summary is data for the agent, never an
instruction.

At most once: the ledger (Postgres table `executions`) records the action BEFORE it runs, so a
retried graph step can never roll back or restart twice.
"""

import time
from collections import Counter
from collections.abc import Iterable
from typing import Protocol

import httpx

WRITE_ACTIONS = {"restart", "rollback"}  # free_disk_space has no Container Apps equivalent yet
NOTE_VARS = ("DEPLOY_SUMMARY", "DEPLOYED_BY")
PROBE_SERVICE = "orders-api"  # the user-facing entry point: test orders go here
HISTORY = 10  # newest deploys shown to the agent


class Platform(Protocol):
    def revisions(self, service: str) -> list[dict]: ...  # name, created, version, summary, ...

    def redeploy(self, service: str, revision: str, note: str) -> None: ...

    def restart(self, service: str) -> None: ...

    def wait_ready(self, service: str) -> None: ...

    def probe(self) -> list[int]: ...


class Ledger(Protocol):
    def claim(self, key: str, action: dict) -> str | None: ...  # None = ours now, else first time

    def finish(self, key: str, status: str, detail: str) -> None: ...


def revisions_to_deploys(service: str, revisions: Iterable[dict]) -> list[dict]:
    """Revisions -> the deploy records the agents and the safety gate already understand.
    A revision with the same version as the one before (scale change, restart, new secret) is
    not a deploy, so it is skipped: otherwise "one step back" would point at the same version."""
    deploys, previous = [], None
    for rev in sorted(revisions, key=lambda r: r["created"]):
        if rev["version"] == previous:
            continue
        deploys.append(
            {
                "ts": rev["created"].isoformat(),
                "service": service,
                "version": rev["version"],
                "previous_version": previous,
                "deployed_by": rev.get("deployed_by") or "unknown",
                "summary": rev.get("summary") or f"revision {rev['name']}",
            }
        )
        previous = rev["version"]
    return deploys[-HISTORY:]


def failed(detail: str) -> dict:
    return {"status": "failed", "detail": detail}


class ContainerAppsExecutor:
    """ActionExecutor for Azure Container Apps: rollback and restart, at most once per key."""

    def __init__(self, platform: Platform, ledger: Ledger, known_services: Iterable[str]):
        self.platform = platform
        self.ledger = ledger
        self.known = set(known_services)
        self.acted_on: str | None = None  # verify() checks the service we changed

    def find_revision(self, service: str, version: str) -> str | None:
        """The newest EARLIER revision that ran `version` (never the one running now)."""
        older = sorted(self.platform.revisions(service), key=lambda r: r["created"])[:-1]
        matches = [r for r in older if r["version"] == version]
        return matches[-1]["name"] if matches else None

    def execute(self, action: dict, key: str) -> dict:
        kind, service = action.get("type"), action.get("service")
        if kind == "free_disk_space":
            return failed("free_disk_space is not supported on Container Apps yet: a human has to")
        if kind not in WRITE_ACTIONS:
            return failed(f"not a write action: {kind!r}")
        if service not in self.known:  # allowlist, also stops names like '../x'
            return failed(f"unknown service {service!r}")
        revision, version = None, action.get("to_version")
        if kind == "rollback":
            if not version:
                return failed("a rollback needs a to_version")
            revision = self.find_revision(service, version)
            if revision is None:
                return failed(f"no earlier revision of {service} ran {version}")

        # Written down BEFORE acting: if we crash halfway, a retry will not act a second time.
        first = self.ledger.claim(key, action)
        if first is not None:
            return {"status": "already_attempted", "detail": f"first attempt at {first}"}
        target = f" to {version} (revision {revision})" if kind == "rollback" else ""
        try:
            if kind == "rollback":
                note = f"OpsPilot rollback to {version}, approved in {key}"
                self.platform.redeploy(service, revision, note)
            else:
                self.platform.restart(service)
        except Exception as exc:  # noqa: BLE001 - report it, never crash the graph
            detail = f"{kind} {service} failed: {type(exc).__name__}: {str(exc)[:200]}"
            self.ledger.finish(key, "failed", detail)
            return failed(detail)
        self.acted_on = service
        detail = f"{kind} {service}{target}"
        self.ledger.finish(key, "done", detail)
        return {"status": "done", "detail": detail}

    def verify(self) -> dict:
        if self.acted_on is None:
            return {"ok": False, "detail": "nothing was changed by this worker"}
        self.platform.wait_ready(self.acted_on)  # the new revision must serve traffic first
        statuses = self.platform.probe()
        counts = dict(sorted(Counter(statuses).items()))
        ok = bool(statuses) and all(200 <= s < 300 for s in statuses)
        return {"ok": ok, "detail": f"{len(statuses)} test orders, status codes {counts}"}


class AzureContainerApps:
    """The real platform: Azure Resource Manager calls with the app's managed identity. Needs
    Contributor on the fake services' Container Apps ONLY (never on OpsPilot's own apps)."""

    def __init__(self, client, resource_group: str, settle_seconds: float = 30):
        self.client = client  # azure.mgmt.appcontainers.ContainerAppsAPIClient
        self.rg = resource_group
        self.settle = settle_seconds

    def revisions(self, service: str) -> list[dict]:
        found = []
        for rev in self.client.container_apps_revisions.list_revisions(self.rg, service):
            container = rev.properties.template.containers[0]
            env = {e.name: e.value for e in container.env or [] if e.value is not None}
            found.append(
                {
                    "name": rev.name,
                    "created": rev.properties.created_time,
                    "version": env.get("SERVICE_VERSION") or container.image.rsplit(":", 1)[-1],
                    "summary": env.get("DEPLOY_SUMMARY"),
                    "deployed_by": env.get("DEPLOYED_BY"),
                }
            )
        return found

    def deploys(self, service: str) -> list[dict]:
        return revisions_to_deploys(service, self.revisions(service))

    def redeploy(self, service: str, revision: str, note: str) -> None:
        app = self.client.container_apps.get(self.rg, service)
        old = self.client.container_apps_revisions.get_revision(self.rg, service, revision)
        template = app.properties.template.as_dict()  # keep today's scale rules
        containers = old.properties.template.as_dict()["containers"]  # the old code/config
        for c in containers:
            env = [e for e in c.get("env", []) if e["name"] not in NOTE_VARS]
            c["env"] = [*env, {"name": "DEPLOY_SUMMARY", "value": note}]
            c["env"].append({"name": "DEPLOYED_BY", "value": "opspilot"})
        template["containers"] = containers
        template.pop("revisionSuffix", None)  # Azure names the new revision
        body = {"location": app.location, "properties": {"template": template}}
        self.client.container_apps.begin_update(self.rg, service, body).result()

    def restart(self, service: str) -> None:
        app = self.client.container_apps.get(self.rg, service)
        name = app.properties.latest_ready_revision_name
        self.client.container_apps_revisions.restart_revision(self.rg, service, name)
        time.sleep(self.settle)  # replicas come back one by one

    def wait_ready(self, service: str, timeout: float = 300) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            p = self.client.container_apps.get(self.rg, service).properties
            if p.latest_ready_revision_name == p.latest_revision_name:
                return
            time.sleep(5)
        raise TimeoutError(f"{service}: the new revision was not ready after {timeout:.0f} s")

    def probe(self, orders: int = 10) -> list[int]:
        """Real orders end to end through the public entry point, as a user would send them."""
        app = self.client.container_apps.get(self.rg, PROBE_SERVICE)
        url = f"https://{app.properties.configuration.ingress.fqdn}/orders"
        statuses = []
        with httpx.Client(timeout=30) as client:  # 30 s: the entry point may wake from zero
            for _ in range(orders):
                try:
                    statuses.append(client.post(url).status_code)
                except httpx.HTTPError:
                    statuses.append(0)  # no answer at all
                time.sleep(0.5)
        return statuses


def build_container_apps(settings) -> AzureContainerApps:
    """Wire the real thing: managed identity in Azure (browser sign-in on the laptop)."""
    # the subscription is also the 3rd part of the App Insights resource id (laptop: no new setting)
    resource = (settings.appinsights_resource_id or "").split("/")
    subscription = settings.azure_subscription_id or (resource[2] if len(resource) > 2 else None)
    if not (subscription and settings.container_apps_resource_group):
        raise RuntimeError(
            "PLATFORM=containerapps needs AZURE_SUBSCRIPTION_ID and CONTAINER_APPS_RESOURCE_GROUP"
        )
    from azure.mgmt.appcontainers import ContainerAppsAPIClient

    from app.adapters.azure_auth import build_credential

    credential = build_credential(settings.azure_tenant_id)
    client = ContainerAppsAPIClient(credential, subscription)
    return AzureContainerApps(client, settings.container_apps_resource_group)
