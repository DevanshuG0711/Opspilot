from pathlib import Path

from azure.cosmos import CosmosClient, PartitionKey

DIMENSIONS = 1536  # text-embedding-3-small output size
THROUGHPUT = 400  # RU/s; keeps repolens + opspilot within the 1000 free tier

VECTOR_POLICY = {
    "vectorEmbeddings": [
        {
            "path": "/embedding",
            "dataType": "float32",
            "distanceFunction": "cosine",
            "dimensions": DIMENSIONS,
        }
    ]
}
INDEXING_POLICY = {
    "indexingMode": "consistent",
    "includedPaths": [{"path": "/*"}],
    "excludedPaths": [{"path": "/embedding/*"}, {"path": '/"_etag"/?'}],
    "vectorIndexes": [{"path": "/embedding", "type": "quantizedFlat"}],
}
QUERY = (
    "SELECT TOP @k c.title, c.file, c.text, VectorDistance(c.embedding, @emb) AS score "
    "FROM c ORDER BY VectorDistance(c.embedding, @emb)"
)


def open_container(endpoint: str, key: str, database: str):
    """Create database + container if missing (safe to run many times)."""
    client = CosmosClient(endpoint, credential=key)
    db = client.create_database_if_not_exists(id=database)
    return db.create_container_if_not_exists(
        id="runbooks",
        partition_key=PartitionKey(path="/id"),
        indexing_policy=INDEXING_POLICY,
        vector_embedding_policy=VECTOR_POLICY,
        offer_throughput=THROUGHPUT,
    )


class CosmosRunbooks:
    """Vector search over runbooks stored in Cosmos DB."""

    def __init__(self, container, embedder):
        self.container = container
        self.embedder = embedder

    def upsert_folder(self, folder: Path) -> int:
        count = 0
        for path in sorted(Path(folder).glob("*.md")):
            text = path.read_text(encoding="utf-8")
            title = text.splitlines()[0].lstrip("# ").strip()
            self.container.upsert_item(
                {
                    "id": path.stem,
                    "title": title,
                    "file": path.name,
                    "text": text,
                    "embedding": self.embedder.embed_query(text),
                }
            )
            count += 1
        return count

    def search(self, query: str, k: int = 2) -> list[dict]:
        params = [
            {"name": "@k", "value": k},
            {"name": "@emb", "value": self.embedder.embed_query(query)},
        ]
        rows = self.container.query_items(
            query=QUERY, parameters=params, enable_cross_partition_query=True
        )
        return list(rows)
