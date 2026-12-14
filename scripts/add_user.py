"""R3: create or update a user who can sign in to OpsPilot's web page, or remove one.

Usage:
    python scripts/add_user.py <username> viewer|approver     asks for the password twice
    python scripts/add_user.py <username> --delete
The password is typed, never passed on the command line (shell history would keep it). Only a
salted scrypt hash is stored. For scripted demos, OPSPILOT_PASSWORD may hold it instead.
"""

import argparse
import getpass
import os
import sys

import psycopg

from app.api.auth import MIN_PASSWORD, USERNAME, hash_password
from app.core.config import get_settings
from app.domain.users import Role, User
from app.persistence.db import single
from app.persistence.users import PostgresUserStore

parser = argparse.ArgumentParser()
parser.add_argument("username")
parser.add_argument("role", nargs="?", choices=[r.value for r in Role])
parser.add_argument("--delete", action="store_true")
args = parser.parse_args()

settings = get_settings()
if not settings.database_url:
    sys.exit("DATABASE_URL is not set: users live in Postgres")
if not USERNAME.match(args.username):
    sys.exit("username: 3-32 characters, lowercase letters, digits, dot, dash or underscore")
if not args.delete and not args.role:
    sys.exit("give a role: viewer or approver")

with psycopg.connect(settings.database_url.get_secret_value(), autocommit=True) as conn:
    users = PostgresUserStore(single(conn))
    if args.delete:
        users.delete(args.username)
        sys.exit(f"removed {args.username} (if it existed)")
    password = os.environ.get("OPSPILOT_PASSWORD")
    if password is None:
        password = getpass.getpass("password: ")
        if getpass.getpass("again: ") != password:
            sys.exit("the two passwords differ")
    if len(password) < MIN_PASSWORD:
        sys.exit(f"password: at least {MIN_PASSWORD} characters")
    users.save(User(username=args.username, role=args.role, password_hash=hash_password(password)))
    print(f"saved {args.username} as {args.role}")
