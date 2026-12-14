"""R4b: build both images and push them to Azure Container Registry, tagged with the git commit.

Usage:
    docker login <registry>.azurecr.io          once, password typed at the prompt
    python scripts/push_images.py <registry>    e.g. opspilotacr (without .azurecr.io)

The tag is the commit the image was built from (e.g. opspilot:3f9c2a1), never "latest": we can
always tell exactly which code runs, and a rollback is "the previous tag". So the working tree
must be clean: an image built from uncommitted changes would carry a tag that lies.
"""

import re
import subprocess
import sys

IMAGES = {"opspilot:local": "opspilot", "opspilot-fake-services:local": "opspilot-fake-services"}


def run(*cmd: str) -> str:
    result = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if result.returncode:
        sys.exit(f"{' '.join(cmd[:3])} failed:\n{result.stderr.strip()}")
    return result.stdout.strip()


if len(sys.argv) != 2 or not re.fullmatch(r"[a-z0-9]{5,50}", sys.argv[1]):
    sys.exit("usage: python scripts/push_images.py <registry name, lowercase letters/digits>")
registry = f"{sys.argv[1]}.azurecr.io"

if run("git", "status", "--porcelain"):  # untracked files too: they would be in the image
    sys.exit("commit your changes first: the image tag must match the code inside it")
commit = run("git", "rev-parse", "--short", "HEAD")

print(f"building images from commit {commit} ...")
subprocess.run(["docker", "compose", "--profile", "app", "build"], check=True)
for local, repo in IMAGES.items():
    remote = f"{registry}/{repo}:{commit}"
    run("docker", "tag", local, remote)
    print(f"pushing {remote} ...")
    subprocess.run(["docker", "push", remote], check=True)
print(f"done. In Azure use tag {commit} for both images.")
