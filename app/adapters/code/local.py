"""The customer's code from folders, one per released version: <root>/<service>/<version>/...

Every check happens here again, at the I/O boundary, even though the tools check paths too:
allowlisted service, version pattern, `allowed_path`, the resolved file must stay inside the
version's folder (no symlink or '..' escape), and a size cap.
"""

from pathlib import Path

from app.domain.code import MAX_FILE_BYTES, VERSION, allowed_path


class LocalCodeSnapshots:
    def __init__(self, root: Path, known_services: set[str]):
        self.root = Path(root).resolve()
        self.known = set(known_services)

    def _base(self, service: str, version: str) -> Path:
        if service not in self.known:
            raise ValueError(f"unknown service '{service}'. Known: {sorted(self.known)}")
        if not VERSION.match(version):
            raise ValueError("version must look like v1.4.2")
        base = self.root / service / version
        if not base.is_dir():
            raise ValueError(f"no code for {service} {version}")
        return base

    def _inside(self, base: Path, path: Path) -> bool:
        return not path.is_symlink() and path.resolve().is_relative_to(base)

    def files(self, service: str, version: str) -> list[str]:
        base = self._base(service, version)
        found = []
        for path in base.rglob("*"):
            rel = path.relative_to(base).as_posix()
            if path.is_file() and allowed_path(rel) and self._inside(base, path):
                found.append(rel)
        return sorted(found)

    def text(self, service: str, version: str, path: str) -> str:
        if not allowed_path(path):
            raise ValueError("path not allowed: give a relative path from list_code_files")
        base = self._base(service, version)
        full = base / path
        if not full.is_file() or not self._inside(base, full):
            raise ValueError(f"no file '{path}' in {service} {version}")
        if full.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(f"'{path}' is too large to read")
        return full.read_text(encoding="utf-8", errors="replace")
