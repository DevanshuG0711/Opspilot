"""Users (R3b): Postgres table `users`, or memory for tests. Parameterised queries only."""

from typing import Protocol

from app.domain.users import User
from app.persistence.db import Connect

SCHEMA = """create table if not exists users (
    username text primary key,
    role text not null,
    password_hash text not null,
    created_at timestamptz not null default now()
)"""


class UserStore(Protocol):
    def get(self, username: str) -> User | None: ...

    def save(self, user: User) -> None: ...

    def delete(self, username: str) -> None: ...


class InMemoryUserStore:
    def __init__(self, users: list[User] = ()):
        self.users = {u.username: u for u in users}

    def get(self, username: str) -> User | None:
        return self.users.get(username)

    def save(self, user: User) -> None:
        self.users[user.username] = user

    def delete(self, username: str) -> None:
        self.users.pop(username, None)


class PostgresUserStore:
    def __init__(self, connect: Connect):
        self.connect = connect
        with connect() as conn, conn.transaction():
            conn.execute(SCHEMA)

    def get(self, username: str) -> User | None:
        with self.connect() as conn:
            row = conn.execute(
                "select username, role, password_hash from users where username = %s",
                (username,),
            ).fetchone()
        return User(username=row[0], role=row[1], password_hash=row[2]) if row else None

    def save(self, user: User) -> None:
        with self.connect() as conn, conn.transaction():
            conn.execute(
                "insert into users (username, role, password_hash) values (%s, %s, %s) "
                "on conflict (username) do update "
                "set role = excluded.role, password_hash = excluded.password_hash",
                (user.username, user.role, user.password_hash),
            )

    def delete(self, username: str) -> None:
        with self.connect() as conn, conn.transaction():
            conn.execute("delete from users where username = %s", (username,))
