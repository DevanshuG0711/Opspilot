"""R7c: build the Postgres incident memory adapter (with embeddings when configured)."""

from app.adapters.llm.factory import build_embeddings
from app.adapters.memory.postgres import PostgresIncidentMemory
from app.core.config import Settings
from app.persistence.db import Connect


def build_incident_memory(
    settings: Settings, connect: Connect, *, use_embeddings: bool = True
) -> PostgresIncidentMemory:
    embedder = None
    if (
        use_embeddings
        and settings.azure_openai_base_url
        and settings.azure_openai_api_key
        and settings.azure_openai_embedding_deployment
    ):
        embedder = build_embeddings(settings)
    return PostgresIncidentMemory(connect, embedder=embedder)
