"""R7c: incident memory adapters (Postgres Option A + in-memory for tests).

Why Postgres instead of a second Cosmos container? Cosmos `repolens-cosmos-dev` is shared on the
1000 RU/s free tier and `runbooks` already holds 400 RU/s. Postgres is already running for
incidents/jobs/checkpoints, gives us a GIN index for exact `Problem.key` lookup, and Python
cosine similarity over jsonb embeddings is instant for hundreds to thousands of incidents.

Every query is parameterised (%s): values never become part of the SQL text.
"""

from psycopg.types.json import Jsonb

from app.domain.memory import MemoryEntry, MemoryMatch
from app.persistence.db import Connect
from app.services.memory import MIN_SCORE, rank_matches

SCHEMA = """create table if not exists incident_memory (
    incident_id text primary key,
    problem_keys text[] not null default '{}',
    entry jsonb not null,
    embedding jsonb,
    updated_at timestamptz not null default now()
)"""

INDEX = """create index if not exists incident_memory_keys_idx
    on incident_memory using gin (problem_keys)"""

UPSERT = """insert into incident_memory (incident_id, problem_keys, entry, embedding)
values (%s, %s, %s, %s)
on conflict (incident_id) do update
set problem_keys = excluded.problem_keys,
    entry = excluded.entry,
    embedding = coalesce(excluded.embedding, incident_memory.embedding),
    updated_at = now()"""


class InMemoryIncidentMemory:
    """In-memory store for tests and --no-db runs."""

    def __init__(self, embedder=None, min_score: float = MIN_SCORE):
        self.rows: dict[str, tuple[MemoryEntry, list[float] | None]] = {}
        self.embedder = embedder
        self.min_score = min_score

    def upsert(self, entry: MemoryEntry, embedding: list[float] | None = None) -> None:
        if embedding is None and self.embedder is not None:
            embedding = self.embedder.embed_query(entry.summary_text)
        self.rows[entry.incident_id] = (entry, embedding)

    def find_similar(
        self,
        problem_keys: list[str],
        query: str,
        *,
        exclude_id: str | None = None,
        k: int = 3,
    ) -> list[MemoryMatch]:
        candidates = list(self.rows.values())
        exact = rank_matches(
            candidates,
            problem_keys,
            None,
            exclude_id=exclude_id,
            k=k,
            min_score=self.min_score,
        )
        if len(exact) >= k or self.embedder is None or not query.strip():
            return exact
        q_emb = self.embedder.embed_query(query)
        return rank_matches(
            candidates,
            problem_keys,
            q_emb,
            exclude_id=exclude_id,
            k=k,
            min_score=self.min_score,
        )


class PostgresIncidentMemory:
    """Postgres-backed incident memory: GIN exact Problem.key lookup, then cosine vector match."""

    def __init__(self, connect: Connect, embedder=None, min_score: float = MIN_SCORE):
        self.connect = connect
        self.embedder = embedder
        self.min_score = min_score
        with connect() as conn, conn.transaction():
            conn.execute(SCHEMA)
            conn.execute(INDEX)

    def upsert(self, entry: MemoryEntry, embedding: list[float] | None = None) -> None:
        if embedding is None and self.embedder is not None:
            embedding = self.embedder.embed_query(entry.summary_text)
        with self.connect() as conn, conn.transaction():
            conn.execute(
                UPSERT,
                (
                    entry.incident_id,
                    list(entry.problem_keys),
                    Jsonb(entry.model_dump(mode="json")),
                    Jsonb(embedding) if embedding is not None else None,
                ),
            )

    def all_entries(self) -> list[MemoryEntry]:
        with self.connect() as conn:
            rows = conn.execute(
                "select entry from incident_memory order by incident_id desc"
            ).fetchall()
        return [MemoryEntry.model_validate(entry) for (entry,) in rows]

    def _exact_rows(
        self, problem_keys: list[str], exclude_id: str | None
    ) -> list[tuple[MemoryEntry, list[float] | None]]:
        if not problem_keys:
            return []
        sql = "select entry from incident_memory where problem_keys && %s::text[]"
        params: list = [list(problem_keys)]
        if exclude_id is not None:
            sql += " and incident_id <> %s"
            params.append(exclude_id)
        with self.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [(MemoryEntry.model_validate(entry), None) for (entry,) in rows]

    def _vector_rows(self, exclude_ids: set[str]) -> list[tuple[MemoryEntry, list[float] | None]]:
        sql = "select entry, embedding from incident_memory where embedding is not null"
        params: list = []
        if exclude_ids:
            sql += " and not (incident_id = any(%s::text[]))"
            params.append(sorted(exclude_ids))
        with self.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [(MemoryEntry.model_validate(entry), emb) for entry, emb in rows]

    def find_similar(
        self,
        problem_keys: list[str],
        query: str,
        *,
        exclude_id: str | None = None,
        k: int = 3,
    ) -> list[MemoryMatch]:
        if k <= 0:
            return []
        exact = rank_matches(
            self._exact_rows(problem_keys, exclude_id),
            problem_keys,
            None,
            exclude_id=exclude_id,
            k=k,
            min_score=self.min_score,
        )
        if len(exact) >= k or self.embedder is None or not query.strip():
            return exact
        skip = {m.entry.incident_id for m in exact}
        if exclude_id is not None:
            skip.add(exclude_id)
        q_emb = self.embedder.embed_query(query)
        vector = rank_matches(
            self._vector_rows(skip),
            [],
            q_emb,
            exclude_id=exclude_id,
            k=k - len(exact),
            min_score=self.min_score,
        )
        return exact + vector
