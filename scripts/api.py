"""R3: start OpsPilot's API and web page on http://127.0.0.1:8000 (this machine only).

Usage:
    python scripts/api.py [--port 8000]
Needs DATABASE_URL and JWT_SECRET (32+ random characters) in .env, and users made with
scripts/add_user.py. Decisions made on the page are carried out by scripts/worker.py.
"""

import argparse
import sys

import uvicorn

from app.api.app import ApiDeps, create_app
from app.api.auth import check_secret
from app.core.config import get_settings
from app.persistence.investigations import read_fix, read_investigation
from app.persistence.stores import open_stores

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=8000)
# in a container 0.0.0.0 is needed; compose still publishes it on 127.0.0.1 of this laptop only
parser.add_argument("--host", default="127.0.0.1")
# only on Azure Container Apps, where the ingress is the only way in: trust its X-Forwarded-For
parser.add_argument("--behind-proxy", action="store_true")
args = parser.parse_args()

settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set: incidents, users and jobs live in Postgres")
secret = settings.jwt_secret.get_secret_value() if settings.jwt_secret else None
try:
    check_secret(secret)
except RuntimeError as exc:
    sys.exit(f'{exc}. Make one: python -c "import secrets; print(secrets.token_urlsafe(48))"')

with open_stores(settings.database_url.get_secret_value()) as db:
    deps = ApiDeps(
        incidents=db.incidents,
        users=db.users,
        jobs=db.jobs,
        investigation=lambda thread_id: read_investigation(db.saver, thread_id),
        fix=lambda thread_id: read_fix(db.saver, thread_id),  # R6e: <incident>-fix
        jwt_secret=secret,
        behind_proxy=args.behind_proxy,
    )
    # default 127.0.0.1: reachable from this laptop only, not from the office network
    uvicorn.run(create_app(deps), host=args.host, port=args.port)
