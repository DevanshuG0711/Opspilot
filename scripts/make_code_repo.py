"""R5e: turn data/customer_code into a real git repository for the demo "customer" on GitHub.

One folder per service, one commit per release in deploy order, and one tag per release named
<service>-<version>: the tag is how OpsPilot finds the exact code of the version that runs.

Usage:
    python scripts/make_code_repo.py <new empty folder>
Then create an EMPTY private repository on GitHub (no README) and push, as the script prints.
Only data/customer_code goes in: never this repository, its .env or its fake services (their
FAULT_MODE switches would give every answer away).
"""

import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = Path("data/customer_code").resolve()
# (service, version, commit message) in the order they were deployed (data/scenarios/*/deploys)
RELEASES = [
    ("orders-api", "v2.2.0", "Add order notes field"),
    ("payments-api", "v1.4.1", "Fix currency rounding"),
    ("orders-api", "v2.3.0", "Faster order lookup"),
    ("payments-api", "v1.4.2", "Reduce DB connection pool size from 20 to 5"),
    ("orders-api", "v2.4.0", "Upgrade to payments-client 3.0 (sends charge amounts in cents)"),
]
README = "# Shop services\n\nOne folder per service. Releases are tagged <service>-<version>.\n"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True)


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    repo = Path(sys.argv[1]).resolve()
    if repo.exists() and any(repo.iterdir()):
        sys.exit(f"{repo} is not empty: give a new folder")
    if repo.is_relative_to(Path.cwd().resolve()):
        sys.exit("give a folder OUTSIDE this repository (a repo inside a repo is confusing)")
    identity = {}
    for key in ("user.name", "user.email"):
        command = ["git", "config", "--local", key]  # exit 1 = not set: checked just below
        found = subprocess.run(command, check=False, capture_output=True, text=True)
        if not found.stdout.strip():
            sys.exit(f"set {key} in THIS repository first (git config --local {key} ...)")
        identity[key] = found.stdout.strip()
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")  # keep LF: line numbers are answer keys
    for key in ("user.name", "user.email"):  # this repo's (personal) identity, never a global one
        git(repo, "config", key, identity[key])
    (repo / "README.md").write_text(README, encoding="utf-8")
    for service, version, message in RELEASES:
        target = repo / service
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(SOURCE / service / version, target)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"{service} {version}: {message}")
        git(repo, "tag", f"{service}-{version}")
        print(f"tagged {service}-{version}")
    print(
        f"\nDone: {repo}\nNext: create an EMPTY private GitHub repository, then:\n"
        f"  cd {repo}\n"
        "  git remote add origin https://github.com/<you>/<repo>.git\n"
        "  git push -u origin main --tags"
    )


if __name__ == "__main__":
    main()
