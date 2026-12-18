"""R5e: the GitHub code reader against a fake GitHub (no network): it reads the tagged release
of the asked version, keeps to the service's folder and the same path rules as the local reader,
and never leaks its token."""

import hashlib
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.code.factory import build_code_reader
from app.adapters.code.github import CodeSourceError, GitHubCodeReader
from app.adapters.code.local import LocalCodeSnapshots
from app.core.config import Settings

KNOWN = {"orders-api", "payments-api"}
LOCAL = Path("data/customer_code")
TOKEN = "github_pat_TOPSECRET"
REPO = "acme/shop"


def sha(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


class FakeGitHub:
    """Two releases of payments-api (as two tagged commits) plus traps in each tree."""

    def __init__(self, annotated: bool = False):
        self.blobs: dict[str, bytes] = {}
        self.objects: dict[str, dict] = {}
        self.refs: dict[str, dict] = {}
        self.calls: list[str] = []
        self.auth: set[str | None] = set()
        for version in ("v1.4.1", "v1.4.2"):
            entries = []
            for path in sorted((LOCAL / "payments-api" / version).rglob("*")):
                if path.is_file():
                    rel = path.relative_to(LOCAL / "payments-api" / version).as_posix()
                    entries.append(self.blob(f"payments-api/{rel}", path.read_bytes()))
            entries += [
                self.blob("payments-api/.env", b"KEY=TRAP"),
                self.blob("payments-api/app/secrets.py", b"TRAP"),
                self.blob("orders-api/app/main.py", b"other service"),
                self.blob("payments-api/big.py", b"x", size=10_000_000),
                {"path": "payments-api/link.py", "mode": "120000", "type": "blob", "sha": sha("l")},
                {"path": "payments-api/sub", "mode": "160000", "type": "commit", "sha": sha("s")},
            ]
            tree, commit = sha(f"tree{version}"), sha(f"commit{version}")
            self.objects[f"trees/{tree}"] = {"tree": entries, "truncated": False}
            self.objects[f"commits/{commit}"] = {"tree": {"sha": tree}}
            target = {"type": "commit", "sha": commit}
            if annotated:
                tag = sha(f"tag{version}")
                self.objects[f"tags/{tag}"] = {"object": target}
                target = {"type": "tag", "sha": tag}
            self.refs[f"payments-api-{version}"] = {"object": target}

    def blob(self, path: str, body: bytes, size: int | None = None) -> dict:
        blob_sha = hashlib.sha1(path.encode() + body).hexdigest()
        self.blobs[blob_sha] = body
        return {
            "path": path,
            "mode": "100644",
            "type": "blob",
            "sha": blob_sha,
            "size": size or len(body),
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # read-only
        assert request.url.host == "api.github.com"
        self.auth.add(request.headers.get("authorization"))
        path = request.url.path.removeprefix(f"/repos/{REPO}/git/")
        self.calls.append(path)
        if path.startswith("ref/tags/"):
            ref = self.refs.get(path.removeprefix("ref/tags/"))
            return httpx.Response(200, json=ref) if ref else httpx.Response(404)
        if path.startswith("blobs/"):
            assert request.headers["accept"] == "application/vnd.github.raw+json"
            return httpx.Response(200, content=self.blobs[path.removeprefix("blobs/")])
        if path in self.objects:
            return httpx.Response(200, json=self.objects[path])
        return httpx.Response(404)


def reader(github=None, token=TOKEN):
    github = github or FakeGitHub()
    return GitHubCodeReader(REPO, KNOWN, token, transport=httpx.MockTransport(github)), github


def test_lists_the_same_files_as_the_local_reader_and_no_traps():
    code, github = reader()
    local = LocalCodeSnapshots(LOCAL, KNOWN)
    for version in ("v1.4.1", "v1.4.2"):
        files = code.files("payments-api", version)
        assert set(local.files("payments-api", version)) <= set(files)
        assert not {".env", "app/secrets.py", "link.py", "sub"} & set(files)
        assert all(not f.startswith("orders-api") for f in files)
    assert github.auth == {f"Bearer {TOKEN}"}


@pytest.mark.parametrize("annotated", [False, True])
def test_reads_the_tagged_release_of_the_asked_version(annotated):
    code, _ = reader(FakeGitHub(annotated))
    local = LocalCodeSnapshots(LOCAL, KNOWN)
    for version in ("v1.4.1", "v1.4.2"):
        assert code.text("payments-api", version, "app/config.py") == local.text(
            "payments-api", version, "app/config.py"
        )
    assert code.text("payments-api", "v1.4.1", "app/config.py") != code.text(
        "payments-api", "v1.4.2", "app/config.py"
    )


def test_tree_is_fetched_once_per_release():
    code, github = reader()
    code.files("payments-api", "v1.4.2")
    code.text("payments-api", "v1.4.2", "app/config.py")
    code.text("payments-api", "v1.4.2", "app/db.py")
    assert sum(c.startswith("trees/") for c in github.calls) == 1


@pytest.mark.parametrize(
    ("service", "version", "path", "message"),
    [
        ("billing-api", "v1.4.2", "app/config.py", "unknown service"),
        ("payments-api", "main", "app/config.py", "version must look like"),
        ("payments-api", "v9.9.9", "app/config.py", "no code for"),
        ("payments-api", "v1.4.2", "../orders-api/app/main.py", "path not allowed"),
        ("payments-api", "v1.4.2", ".env", "path not allowed"),
        ("payments-api", "v1.4.2", "link.py", "no file"),
        ("payments-api", "v1.4.2", "big.py", "too large"),
    ],
)
def test_refuses_what_it_must_not_read(service, version, path, message):
    code, _ = reader()
    with pytest.raises(ValueError, match=message):
        code.text(service, version, path)


def test_the_token_never_appears_in_errors():
    def broken(request):
        raise httpx.ConnectError(f"cannot reach {request.url} with {request.headers}")

    code = GitHubCodeReader(REPO, KNOWN, TOKEN, transport=httpx.MockTransport(broken))
    with pytest.raises(CodeSourceError) as failed:
        code.files("payments-api", "v1.4.2")
    assert TOKEN not in str(failed.value) and failed.value.__cause__ is None

    denied = GitHubCodeReader(
        REPO, KNOWN, TOKEN, transport=httpx.MockTransport(lambda r: httpx.Response(401))
    )
    with pytest.raises(CodeSourceError, match="HTTP 401"):
        denied.files("payments-api", "v1.4.2")


def test_public_repo_needs_no_token_and_bad_repo_names_are_refused():
    code, github = reader(token=None)
    code.files("payments-api", "v1.4.2")
    assert github.auth == {None}
    for bad in ("acme", "acme/shop/x", "../x/y", "acme/shop?x=1", "https://github.com/acme/shop"):
        with pytest.raises(ValueError):
            GitHubCodeReader(bad, KNOWN)


def test_factory_picks_github_when_code_repo_is_set(tmp_path):
    github = build_code_reader(Settings(code_repo=REPO, github_token=SecretStr(TOKEN)), KNOWN)
    assert isinstance(github, GitHubCodeReader)
    local = build_code_reader(Settings(code_repo=None), KNOWN)
    assert isinstance(local, LocalCodeSnapshots)
    assert build_code_reader(Settings(code_repo=None), KNOWN, tmp_path / "missing") is None
