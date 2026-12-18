"""Which customer code OpsPilot reads (R5e): GitHub when CODE_REPO is set, else the local
snapshot folders (data/customer_code, used by benchmarks and laptop runs)."""

from pathlib import Path

from app.adapters.code.github import GitHubCodeReader
from app.adapters.code.local import LocalCodeSnapshots
from app.core.config import Settings

LOCAL_ROOT = Path("data/customer_code")


def build_code_reader(
    settings: Settings, known_services: set[str], local_root: Path = LOCAL_ROOT
) -> GitHubCodeReader | LocalCodeSnapshots | None:
    if settings.code_repo:
        token = settings.github_token.get_secret_value() if settings.github_token else None
        return GitHubCodeReader(settings.code_repo, known_services, token)
    if local_root.is_dir():
        return LocalCodeSnapshots(local_root, known_services)
    return None
