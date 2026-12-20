"""R7d: local JSON+log fixture adapter for offline pipeline-failure tests."""

import json
from pathlib import Path


class LocalPipelineFixture:
    """Reads `<dir>/<run_id>.json` + `<dir>/<run_id>.log` (no network, no token)."""

    def __init__(self, folder: Path | str):
        self.folder = Path(folder)
        self.reruns: list[int] = []

    def failed_runs(self, limit: int = 10) -> list[dict]:
        runs = []
        for path in sorted(self.folder.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("conclusion") == "failure":
                runs.append(data)
        return runs[:limit]

    def run(self, run_id: int) -> dict:
        path = self.folder / f"{int(run_id)}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def failed_log(self, run_id: int) -> str:
        path = self.folder / f"{int(run_id)}.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def rerun_failed(self, run_id: int) -> dict:
        rid = int(run_id)
        self.reruns.append(rid)
        return {"run_id": rid, "http_status": 201}
