"""The customer's code on GitHub, read at the exact release that is running (R5e).

Layout: one repository, one folder per service, one git tag per released version:
    <repo>/<service>/...        tag <service>-<version>   e.g. payments-api-v1.4.2
A tag names one commit, so OpsPilot reads exactly the code released as the running version,
not whatever main looks like today.

Read-only by construction: only GET requests, and the token should be a fine-grained one for
this ONE repository with "Contents: read-only". The token is never put in an error or a log.
The same checks as the local reader run here again: allowlisted service, version pattern,
`allowed_path`, regular files only (no symlinks, no submodules) and a size cap.
"""

import re

import httpx

from app.domain.code import MAX_FILE_BYTES, VERSION, allowed_path

API = "https://api.github.com"
REPO = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
FILE_MODES = {"100644", "100755"}  # regular files; 120000 = symlink, 160000 = submodule


class CodeSourceError(Exception):
    pass


class GitHubCodeReader:
    def __init__(
        self,
        repo: str,
        known_services: set[str],
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        if not REPO.match(repo):
            raise ValueError("CODE_REPO must look like owner/name")
        self.repo = repo
        self.known = set(known_services)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "opspilot-code-reader",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        # redirects are not followed: the answer must come from api.github.com itself
        self._client = httpx.Client(base_url=API, headers=headers, timeout=10, transport=transport)
        self._trees: dict[tuple[str, str], dict[str, tuple[str, int]]] = {}  # tags do not move

    def _get(self, path: str, raw: bool = False) -> httpx.Response:
        accept = {"Accept": "application/vnd.github.raw+json"} if raw else None
        try:
            response = self._client.get(f"/repos/{self.repo}/{path}", headers=accept)
        except httpx.HTTPError as exc:
            # `from None`: never chain an error that might carry request details
            raise CodeSourceError(f"GitHub not reachable ({type(exc).__name__})") from None
        if response.status_code >= 300:
            raise CodeSourceError(f"GitHub answered HTTP {response.status_code}")
        return response

    def _commit(self, service: str, version: str) -> str:
        try:
            obj = self._get(f"git/ref/tags/{service}-{version}").json()["object"]
        except CodeSourceError as exc:
            if "HTTP 404" in str(exc):
                raise ValueError(f"no code for {service} {version} (no tag)") from None
            raise
        for _ in range(3):  # an annotated tag points at a tag object, which points at the commit
            if obj.get("type") != "tag":
                break
            obj = self._get(f"git/tags/{obj['sha']}").json()["object"]
        if obj.get("type") != "commit" or not SHA.match(obj.get("sha", "")):
            raise CodeSourceError(f"tag {service}-{version} does not point at a commit")
        return obj["sha"]

    def _tree(self, service: str, version: str) -> dict[str, tuple[str, int]]:
        if service not in self.known:
            raise ValueError(f"unknown service '{service}'. Known: {sorted(self.known)}")
        if not VERSION.match(version):
            raise ValueError("version must look like v1.4.2")
        if (service, version) in self._trees:
            return self._trees[(service, version)]
        commit = self._get(f"git/commits/{self._commit(service, version)}").json()
        tree_sha = commit["tree"]["sha"]
        if not SHA.match(tree_sha):
            raise CodeSourceError("unexpected tree id from GitHub")
        tree = self._get(f"git/trees/{tree_sha}?recursive=1").json()
        if tree.get("truncated"):
            raise CodeSourceError("repository too large to list in one call")
        prefix = f"{service}/"
        files = {}
        for entry in tree.get("tree", []):
            path = entry.get("path", "")
            if entry.get("type") != "blob" or entry.get("mode") not in FILE_MODES:
                continue
            if not path.startswith(prefix) or not SHA.match(entry.get("sha", "")):
                continue
            rel = path[len(prefix) :]
            if allowed_path(rel):
                files[rel] = (entry["sha"], int(entry.get("size", 0)))
        if not files:
            raise ValueError(f"no code for {service} {version}")
        self._trees[(service, version)] = files
        return files

    def files(self, service: str, version: str) -> list[str]:
        return sorted(self._tree(service, version))

    def text(self, service: str, version: str, path: str) -> str:
        if not allowed_path(path):
            raise ValueError("path not allowed: give a relative path from list_code_files")
        found = self._tree(service, version).get(path)
        if found is None:
            raise ValueError(f"no file '{path}' in {service} {version}")
        sha, size = found
        if size > MAX_FILE_BYTES:
            raise ValueError(f"'{path}' is too large to read")
        body = self._get(f"git/blobs/{sha}", raw=True).content
        if len(body) > MAX_FILE_BYTES:
            raise ValueError(f"'{path}' is too large to read")
        return body.decode("utf-8", errors="replace")
