"""R7d: GitHub Actions reader (GET-only) and rerunner (POST-only).

Security rules matching `app/adapters/code/github.py` and `github_pr.py`:
- Read and write are separate classes (`GitHubActionsReader` vs `GitHubActionsRerunner`).
- Tokens never appear in error strings or logs (`from None`).
- Zip log archives are extracted in memory with strict entry count and uncompressed size caps
  (zip-bomb protection) and only `.txt` / `.log` text entries are read.
"""

import io
import re
import zipfile

import httpx

API = "https://api.github.com"
REPO = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}$")
MAX_ZIP_BYTES = 10 * 1024 * 1024  # 10 MB compressed download cap
MAX_LOG_BYTES = 2 * 1024 * 1024  # 2 MB total uncompressed text cap
MAX_ZIP_ENTRIES = 64


class PipelineError(RuntimeError):
    pass


def _extract_logs(archive: bytes) -> str:
    """Safely extract text logs from a GitHub Actions logs ZIP archive."""
    if len(archive) > MAX_ZIP_BYTES:
        raise PipelineError("pipeline logs archive exceeded 10 MB cap")
    chunks: list[str] = []
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise PipelineError("pipeline logs archive has too many entries")
            for info in infos:
                name = info.filename
                if info.is_dir() or ".." in name or not name.endswith((".txt", ".log")):
                    continue
                if info.file_size > MAX_LOG_BYTES or total + info.file_size > MAX_LOG_BYTES:
                    raise PipelineError("pipeline logs exceeded uncompressed size cap")
                with zf.open(info) as fp:
                    data = fp.read(MAX_LOG_BYTES - total + 1)
                if total + len(data) > MAX_LOG_BYTES:
                    raise PipelineError("pipeline logs exceeded uncompressed size cap")
                total += len(data)
                chunks.append(f"=== {name} ===\n{data.decode('utf-8', errors='replace')}")
    except zipfile.BadZipFile:
        raise PipelineError("GitHub returned an invalid logs zip archive") from None
    return "\n".join(chunks)


def _headers(token: str | None, user_agent: str) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": user_agent,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _run_dict(repo: str, item: dict, failed_jobs: list[str] | None = None) -> dict:
    return {
        "run_id": int(item["id"]),
        "repo": repo,
        "workflow": str(item.get("name") or ""),
        "head_sha": str(item.get("head_sha") or ""),
        "head_branch": str(item.get("head_branch") or ""),
        "status": str(item.get("status") or ""),
        "conclusion": item.get("conclusion"),
        "attempt": int(item.get("run_attempt") or 1),
        "url": item.get("html_url"),
        "failed_jobs": list(failed_jobs or []),
    }


class GitHubActionsReader:
    """Read-only GitHub Actions client (GET requests only)."""

    def __init__(
        self,
        repo: str,
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        if not REPO.match(repo):
            raise ValueError("repo must look like owner/name")
        self.repo = repo
        self._client = httpx.Client(
            base_url=API,
            headers=_headers(token, "opspilot-actions-reader"),
            timeout=20,
            follow_redirects=False,
            transport=transport,
        )

    def _get(self, path: str, *, allow_redirect: bool = False) -> httpx.Response:
        try:
            response = self._client.get(
                f"/repos/{self.repo}/{path}", follow_redirects=allow_redirect
            )
        except httpx.HTTPError as exc:
            raise PipelineError(f"GitHub not reachable ({type(exc).__name__})") from None
        if response.status_code >= 300:
            raise PipelineError(f"GitHub answered HTTP {response.status_code} on {path}")
        return response

    def failed_runs(self, limit: int = 10) -> list[dict]:
        data = self._get(f"actions/runs?status=failure&per_page={min(max(limit, 1), 30)}").json()
        return [_run_dict(self.repo, item) for item in data.get("workflow_runs", [])[:limit]]

    def _failed_jobs(self, run_id: int) -> list[str]:
        data = self._get(f"actions/runs/{int(run_id)}/jobs?per_page=50").json()
        return [
            str(job.get("name") or "")
            for job in data.get("jobs", [])
            if job.get("conclusion") == "failure"
        ]

    def run(self, run_id: int) -> dict:
        rid = int(run_id)
        item = self._get(f"actions/runs/{rid}").json()
        return _run_dict(self.repo, item, failed_jobs=self._failed_jobs(rid))

    def failed_log(self, run_id: int) -> str:
        rid = int(run_id)
        # GitHub responds with 302 to a short-lived signed blob URL; follow ONLY for this call.
        response = self._get(f"actions/runs/{rid}/logs", allow_redirect=True)
        return _extract_logs(response.content)


class GitHubActionsRerunner:
    """Write-only GitHub Actions client (POST rerun-failed-jobs only)."""

    def __init__(
        self,
        repo: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
    ):
        if not REPO.match(repo):
            raise ValueError("repo must look like owner/name")
        if not token:
            raise ValueError("an Actions write token is required to re-run failed jobs")
        self.repo = repo
        self._client = httpx.Client(
            base_url=API,
            headers=_headers(token, "opspilot-actions-rerunner"),
            timeout=20,
            follow_redirects=False,
            transport=transport,
        )

    def rerun_failed(self, run_id: int) -> dict:
        rid = int(run_id)
        try:
            response = self._client.post(f"/repos/{self.repo}/actions/runs/{rid}/rerun-failed-jobs")
        except httpx.HTTPError as exc:
            raise PipelineError(f"GitHub not reachable ({type(exc).__name__})") from None
        if response.status_code not in (200, 201, 202, 204):
            raise PipelineError(f"GitHub answered HTTP {response.status_code} on rerun")
        return {"run_id": rid, "http_status": response.status_code}
