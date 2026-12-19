"""Runs the customer's tests inside Docker (R6b): the only place their code ever executes.

The code under test is untrusted (and from R6c on, partly written by an LLM), so the container:
- has NO network (`--network none`): nothing can be sent out or downloaded;
- gets NO secrets: `docker run` passes no host environment, only HOME and a bytecode switch;
- sees the code read-only, has a read-only root filesystem and a small /tmp;
- runs as uid 10001 (not root), with every Linux capability dropped and no privilege raising;
- has limits: 512 MB memory (no swap), 1 CPU, 256 processes, and a wall-clock timeout after
  which it is killed.
The image holds the release's pinned requirements + pytest. It is built WITH network, from
wheels only (no package build scripts run), and only from the requirements of the release as
it was shipped: the fix gate (R6d) refuses edits to requirements.txt.
"""

import hashlib
import subprocess
import tempfile
import uuid
from pathlib import Path

from app.adapters.sandbox.common import check_paths, make_out_dir, read_report, tail, write_release
from app.domain.fixes import SuiteRun, SuiteStatus

PYTEST = "pytest==8.3.4"
DOCKERFILE = f"""FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libpq5 \\
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt {PYTEST} \\
    && useradd --uid 10001 --no-create-home runner
USER 10001
WORKDIR /work
"""


def docker_available() -> bool:
    try:
        found = subprocess.run(["docker", "info"], capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return found.returncode == 0


class DockerSandbox:
    def __init__(self, timeout_s: int = 180, memory: str = "512m", build_timeout_s: int = 900):
        self.timeout_s = timeout_s
        self.memory = memory
        self.build_timeout_s = build_timeout_s

    def image_for(self, requirements: str) -> str:
        """One image per set of requirements, reused while they stay the same."""
        digest = hashlib.sha256((DOCKERFILE + requirements).encode()).hexdigest()[:16]
        tag = f"opspilot-sandbox:{digest}"
        exists = subprocess.run(
            ["docker", "image", "inspect", tag], capture_output=True, check=False
        )
        if exists.returncode != 0:
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
                (Path(tmp) / "requirements.txt").write_text(requirements, encoding="utf-8")
                build = subprocess.run(
                    ["docker", "build", "-q", "-t", tag, tmp],
                    capture_output=True,
                    text=True,
                    timeout=self.build_timeout_s,
                    check=False,
                )
            if build.returncode != 0:
                raise RuntimeError(f"sandbox image build failed: {tail(build.stderr)[-500:]}")
        return tag

    def run(self, files: dict[str, str], paths: list[str]) -> SuiteRun:
        paths = check_paths(paths)
        image = self.image_for(files.get("requirements.txt", ""))
        name = f"opspilot-sandbox-{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            write_release(files, work)
            out = make_out_dir(Path(tmp))
            command = [
                "docker", "run", "--rm", "--name", name,
                "--network", "none",
                "--read-only", "--tmpfs", "/tmp:rw,size=64m",
                "--memory", self.memory, "--memory-swap", self.memory,
                "--cpus", "1", "--pids-limit", "256",
                "--user", "10001:10001", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges",
                "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
                "-v", f"{work}:/work:ro", "-v", f"{out}:/out",
                "-w", "/work", image,
                "python", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                "--junitxml=/out/report.xml", *paths,
            ]  # fmt: skip
            try:
                done = subprocess.run(
                    command, capture_output=True, text=True, timeout=self.timeout_s, check=False
                )
            except subprocess.TimeoutExpired:
                subprocess.run(["docker", "kill", name], capture_output=True, check=False)
                # --rm removes it in the background; rm -f waits until it is really gone (and
                # is a no-op if --rm was faster), so no stuck container outlives run()
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
                return SuiteRun(
                    status=SuiteStatus.TIMEOUT, output=f"[sandbox] stopped after {self.timeout_s} s"
                )
            return read_report(done.returncode, out / "report.xml", done.stdout + done.stderr)
