"""Runs a release's tests with a local Python interpreter. NOT a sandbox: no isolation at all.
Only for our own trusted test data on a laptop without Docker (scripts/check_customer_tests.py
--python). OpsPilot's fix flow always uses DockerSandbox."""

import os
import subprocess
import tempfile
from pathlib import Path

from app.adapters.sandbox.common import check_paths, make_out_dir, read_report, write_release
from app.domain.fixes import SuiteRun, SuiteStatus

KEEP_ENV = ("PATH", "SYSTEMROOT", "TEMP", "TMP")  # Windows needs these to start Python at all


class LocalPythonRunner:
    def __init__(self, python: str, timeout_s: int = 300):
        self.python = python
        self.timeout_s = timeout_s

    def run(self, files: dict[str, str], paths: list[str]) -> SuiteRun:
        paths = check_paths(paths)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            write_release(files, work)
            out = make_out_dir(Path(tmp))
            env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            try:
                done = subprocess.run(
                    [self.python, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                     f"--junitxml={out / 'report.xml'}", *paths],
                    cwd=work,  # `python -m` puts this folder first: the customer's `app` package
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_s,
                    check=False,
                )  # fmt: skip
            except subprocess.TimeoutExpired:
                return SuiteRun(status=SuiteStatus.TIMEOUT, output="[local] timed out")
            return read_report(done.returncode, out / "report.xml", done.stdout + done.stderr)
