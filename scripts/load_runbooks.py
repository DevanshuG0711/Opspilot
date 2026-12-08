import sys

from app.adapters.llm.factory import build_embeddings
from app.adapters.runbooks.cosmos import CosmosRunbooks, open_container
from app.core.config import get_settings

s = get_settings()
if not (s.cosmos_endpoint and s.cosmos_key):
    sys.exit("COSMOS_ENDPOINT / COSMOS_KEY missing in .env")

container = open_container(s.cosmos_endpoint, s.cosmos_key.get_secret_value(), s.cosmos_database)
store = CosmosRunbooks(container, build_embeddings(s))
print("loaded:", store.upsert_folder("data/runbooks"), "runbooks")

for q in ["database pool full", "storage ran out", "dependency is very slow"]:
    top = store.search(q, k=1)[0]
    print(f"{q!r:30} -> {top['file']}  (score {top['score']:.3f})")
