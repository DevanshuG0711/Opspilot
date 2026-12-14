"""Passwords and login tokens (R3b).

Passwords: scrypt (in Python's standard library), a deliberately slow hash with a random salt, so
a stolen users table does not give the passwords away. Tokens: JWT signed with HS256 and a server
secret; they expire after 30 minutes. The role inside a token can be trusted only because the
signature is checked, with the algorithm pinned (a token that says "alg: none" is refused).
"""

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from pydantic import BaseModel

from app.domain.users import Role, User

USERNAME = re.compile(r"^[a-z0-9._-]{3,32}$")
MIN_PASSWORD = 12
MIN_SECRET = 32
TOKEN_LIFETIME = timedelta(minutes=30)
ALGORITHM = "HS256"
N, R, P = 2**14, 8, 1  # scrypt cost: ~50 ms per check, on purpose


class Principal(BaseModel):
    """The signed-in user, as proven by a valid token."""

    username: str
    role: Role


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, dklen=32)
    return f"scrypt${N}${R}${P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        again = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
    except ValueError:
        return False
    return hmac.compare_digest(again.hex(), digest)  # same time whatever matches: no timing leak


# Checked when the username does not exist, so "no such user" takes as long as "wrong password":
# the response time cannot be used to find out which usernames exist.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def check_login(user: User | None, password: str) -> bool:
    if user is None:
        verify_password(password, DUMMY_HASH)
        return False
    return verify_password(password, user.password_hash)


def check_secret(secret: str | None) -> str:
    if not secret or len(secret) < MIN_SECRET:
        raise RuntimeError(f"JWT_SECRET missing or shorter than {MIN_SECRET} characters")
    return secret


def make_token(secret: str, user: User, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    claims = {
        "sub": user.username,
        "role": user.role.value,
        "iat": now,
        "exp": now + TOKEN_LIFETIME,
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def read_token(secret: str, token: str) -> Principal:
    """Raises jwt.InvalidTokenError when the token is forged, changed, expired or incomplete."""
    claims = jwt.decode(
        token, secret, algorithms=[ALGORITHM], options={"require": ["sub", "role", "exp"]}
    )
    return Principal(username=claims["sub"], role=claims["role"])
