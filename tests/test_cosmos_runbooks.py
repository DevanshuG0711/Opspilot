from app.adapters.runbooks.cosmos import QUERY, CosmosRunbooks


class FakeEmbedder:
    def embed_query(self, text):
        return [0.1, 0.2]


DISK = {"title": "Disk full", "file": "disk_full.md", "text": "...", "score": 0.9}


class FakeContainer:
    def __init__(self, rows=(DISK,)):
        self.items, self.last_query, self.rows = [], None, list(rows)

    def upsert_item(self, item):
        self.items.append(item)

    def query_items(self, query, parameters, enable_cross_partition_query):
        self.last_query = (query, parameters)
        return iter(self.rows)


def test_upsert_stores_text_and_embedding():
    container = FakeContainer()
    n = CosmosRunbooks(container, FakeEmbedder()).upsert_folder("data/runbooks")
    assert n == 3
    assert {i["id"] for i in container.items} == {
        "db_pool_exhausted",
        "disk_full",
        "slow_dependency",
    }
    assert all(i["embedding"] == [0.1, 0.2] for i in container.items)


def test_search_uses_parameters_not_string_building():
    container = FakeContainer()
    results = CosmosRunbooks(container, FakeEmbedder()).search("disk is full", k=1)
    query, params = container.last_query
    assert query == QUERY and "disk is full" not in query
    assert {p["name"] for p in params} == {"@k", "@emb"}
    assert results[0]["file"] == "disk_full.md"


def test_weak_matches_are_dropped_so_the_agent_gets_no_runbook_instead_of_a_wrong_one():
    weak = {**DISK, "file": "db_pool_exhausted.md", "score": 0.39}  # e.g. a memory-leak query
    container = FakeContainer(rows=[weak])
    assert CosmosRunbooks(container, FakeEmbedder()).search("worker out of memory") == []

    strong = {**DISK, "score": 0.45}
    mixed = FakeContainer(rows=[strong, weak])
    results = CosmosRunbooks(mixed, FakeEmbedder(), min_score=0.42).search("disk full")
    assert [r["score"] for r in results] == [0.45]
