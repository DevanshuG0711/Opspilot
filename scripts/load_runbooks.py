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

checks = [
    "payments-api database connection pool exhausted",
    "no space left on device, disk 97% used",
    "dependency is very slow, payments call timed out",
    "worker ran out of memory",  # no runbook for this: should print "no match"
]
for q in checks:
    hits = store.search(q, k=1)
    match = f"{hits[0]['file']}  (score {hits[0]['score']:.3f})" if hits else "no match"
    print(f"{q!r:55} -> {match}")
