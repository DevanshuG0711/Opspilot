from pathlib import Path

from app.adapters.llm.factory import build_embeddings
from app.adapters.runbooks.cosmos import CosmosRunbooks, open_container
from app.adapters.runbooks.keyword import KeywordRunbooks
from app.core.config import Settings

RUNBOOKS = Path("data/runbooks")


def build_runbook_search(settings: Settings):
    """Cosmos vector search if configured, otherwise local keyword search."""
    if settings.cosmos_endpoint and settings.cosmos_key:
        container = open_container(
            settings.cosmos_endpoint,
            settings.cosmos_key.get_secret_value(),
            settings.cosmos_database,
        )
        return CosmosRunbooks(container, build_embeddings(settings))
    return KeywordRunbooks(RUNBOOKS)
