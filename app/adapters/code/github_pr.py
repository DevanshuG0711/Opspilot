"""R6e: opens ONE pull request in the customer's repository. The only code that writes there.

Never an LLM tool: only the fix graph's last node calls it, after a signed human "accept", and
the ledger makes sure it happens at most once per incident. It uses its own token (fine-grained,
that one repository, Contents + Pull requests: read and write), separate from the read token.

What it can do, by construction:
- create blobs, one tree and one commit on top of the RUNNING release's tag commit;
- create a NEW branch `opspilot/<incident-id>` (never main; an existing branch is an error,
  never overwritten: no force, no update, no delete);
- open a pull request from that branch into main (optionally as a draft).
It never merges, never closes, never touches any other branch. The token never appears in an
error or a log.
"""

import re

import httpx

from app.domain.code import VERSION, allowed_path

API = "https://api.github.com"
REPO = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}$")
BRANCH = re.compile(r"^opspilot/inc-\d{8}-\d{4}-[0-9a-f]{4}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
PR_URL = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/\d+$")
MAX_FILES = 12


class PullRequestError(RuntimeError):
    pass


class GitHubPullRequests:
    def __init__(
        self,
        repo: str,
        known_services: set[str],
        token: str,
        transport: httpx.BaseTransport | None = None,
    ):
        if not REPO.match(repo):
            raise ValueError("CODE_REPO must look like owner/name")
        if not token:
            raise ValueError("a write token is needed to open pull requests")
        self.repo = repo
        self.known = set(known_services)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "opspilot-pull-requests",
            "Authorization": f"Bearer {token}",
        }
        self._client = httpx.Client(base_url=API, headers=headers, timeout=20, transport=transport)

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        assert method in ("GET", "POST")  # nothing here updates or deletes
        try:
            response = self._client.request(method, f"/repos/{self.repo}/{path}", json=body)
        except httpx.HTTPError as exc:
            raise PullRequestError(f"GitHub not reachable ({type(exc).__name__})") from None
        if response.status_code == 422 and path == "git/refs":
            raise PullRequestError("that branch already exists: nothing was overwritten")
        if response.status_code >= 300:
            raise PullRequestError(f"GitHub answered HTTP {response.status_code} on {path}")
        return response.json()

    def _tag_commit(self, service: str, version: str) -> str:
        obj = self._call("GET", f"git/ref/tags/{service}-{version}")["object"]
        for _ in range(3):  # annotated tag -> tag object -> commit
            if obj.get("type") != "tag":
                break
            obj = self._call("GET", f"git/tags/{obj['sha']}")["object"]
        if obj.get("type") != "commit" or not SHA.match(obj.get("sha", "")):
            raise PullRequestError("the release tag does not point at a commit")
        return obj["sha"]

    def open(
        self,
        *,
        branch: str,
        service: str,
        version: str,
        files: dict[str, str],
        title: str,
        body: str,
        draft: bool,
    ) -> dict:
        """files: path inside the service folder -> full new text. Returns number, url, branch."""
        if not BRANCH.match(branch):
            raise ValueError("branch must be opspilot/<incident id>")
        if service not in self.known or not VERSION.match(version):
            raise ValueError("unknown service or version")
        if not files or len(files) > MAX_FILES or not all(allowed_path(p) for p in files):
            raise ValueError("files must be 1-12 allowed source paths")

        base = self._tag_commit(service, version)
        base_tree = self._call("GET", f"git/commits/{base}")["tree"]["sha"]
        tree = []
        for path, text in sorted(files.items()):
            blob = self._call("POST", "git/blobs", {"content": text, "encoding": "utf-8"})
            tree.append(
                {"path": f"{service}/{path}", "mode": "100644", "type": "blob", "sha": blob["sha"]}
            )
        new_tree = self._call("POST", "git/trees", {"base_tree": base_tree, "tree": tree})["sha"]
        commit = self._call(
            "POST", "git/commits", {"message": title, "tree": new_tree, "parents": [base]}
        )["sha"]
        self._call("POST", "git/refs", {"ref": f"refs/heads/{branch}", "sha": commit})
        pull = self._call(
            "POST",
            "pulls",
            {"title": title, "head": branch, "base": "main", "body": body, "draft": draft},
        )
        url = pull.get("html_url", "")
        return {
            "number": int(pull["number"]),
            "url": url if PR_URL.match(url) else None,
            "branch": branch,
            "commit": commit,
            "draft": draft,
        }
