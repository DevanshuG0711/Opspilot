import json
from pathlib import Path

KNOWN_SERVICES = {"orders-api", "payments-api"}


class LocalTelemetry:
    """Reads one scenario folder. Never touches answer.json."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def _check(self, service: str) -> None:
        if service not in KNOWN_SERVICES:
            raise ValueError(f"unknown service '{service}'. Known: {sorted(KNOWN_SERVICES)}")

    def _read_jsonl(self, name: str) -> list[dict]:
        lines = (self.folder / name).read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def get_logs(self, service: str, limit: int = 30) -> list[dict]:
        self._check(service)
        return self._read_jsonl(f"{service}.jsonl")[-limit:]

    def get_metrics(self, service: str) -> dict:
        self._check(service)
        path = self.folder / f"metrics_{service}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def get_deploys(self, service: str) -> list[dict]:
        self._check(service)
        return [d for d in self._read_jsonl("deploys.jsonl") if d["service"] == service]
