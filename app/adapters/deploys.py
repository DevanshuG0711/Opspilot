"""R7a: where the deploy guard reads deploy history from.

Azure (PLATFORM=containerapps): Container Apps revisions (adapters/executor/container_apps.py).
Laptop/tests: a JSONL file like data/scenarios/<name>/deploys.jsonl. Read-only either way.
"""

import json
from pathlib import Path


class FileDeployHistory:
    def __init__(self, path: Path):
        self.path = Path(path)

    def deploys(self, service: str) -> list[dict]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [d for d in (json.loads(line) for line in lines if line) if d["service"] == service]


def build_deploy_history(settings, path: str | None = None):
    """The deploy history to guard, or None (then the deploy guard is off)."""
    if settings.platform == "containerapps":
        from app.adapters.executor.container_apps import build_container_apps

        return build_container_apps(settings)
    return FileDeployHistory(Path(path)) if path else None
