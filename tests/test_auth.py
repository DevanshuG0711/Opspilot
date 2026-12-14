from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.api.auth import (
    check_login,
    check_secret,
    hash_password,
    make_token,
    read_token,
    verify_password,
)
from app.api.ratelimit import RateLimiter
from app.domain.users import Role, User

SECRET = "s" * 40
ALICE = User(username="alice", role=Role.APPROVER, password_hash=hash_password("correct horse 1"))


def test_passwords_are_salted_hashes_that_verify():
    stored = hash_password("correct horse 1")
    assert "correct horse" not in stored
    assert stored != hash_password("correct horse 1")  # random salt: same password, new hash
    assert verify_password("correct horse 1", stored)
    assert not verify_password("correct horse 2", stored)
    assert not verify_password("x", "not-a-hash")


def test_login_fails_the_same_way_for_unknown_users_and_wrong_passwords():
    assert check_login(ALICE, "correct horse 1")
    assert not check_login(ALICE, "wrong")
    assert not check_login(None, "correct horse 1")


def test_a_token_proves_who_and_which_role():
    principal = read_token(SECRET, make_token(SECRET, ALICE))
    assert (principal.username, principal.role) == ("alice", Role.APPROVER)


def test_forged_changed_expired_and_unsigned_tokens_are_refused():
    with pytest.raises(jwt.InvalidTokenError):  # signed with another secret
        read_token(SECRET, make_token("x" * 40, ALICE))
    past = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(jwt.ExpiredSignatureError):
        read_token(SECRET, make_token(SECRET, ALICE, now=past))
    unsigned = jwt.encode({"sub": "alice", "role": "approver", "exp": 9999999999}, None, "none")
    with pytest.raises(jwt.InvalidTokenError):  # "alg: none" must never be accepted
        read_token(SECRET, unsigned)
    header, _, signature = make_token(SECRET, ALICE).split(".")
    viewer_body = jwt.utils.base64url_encode(b'{"sub":"alice","role":"viewer","exp":9999999999}')
    with pytest.raises(jwt.InvalidTokenError):  # body changed, signature no longer matches
        read_token(SECRET, f"{header}.{viewer_body.decode()}.{signature}")


def test_a_short_or_missing_secret_stops_the_api():
    with pytest.raises(RuntimeError):
        check_secret("short")
    with pytest.raises(RuntimeError):
        check_secret(None)
    assert check_secret(SECRET) == SECRET


def test_rate_limit_counts_per_key_inside_the_window():
    now = [0.0]
    limiter = RateLimiter(limit=2, window=60, clock=lambda: now[0])
    assert [limiter.allow("ip-1") for _ in range(3)] == [True, True, False]
    assert limiter.allow("ip-2")  # another key has its own count
    now[0] = 61
    assert limiter.allow("ip-1")  # the window moved on


def test_limiter_forgets_old_keys_so_memory_stays_bounded(monkeypatch):
    from app.api import ratelimit

    monkeypatch.setattr(ratelimit, "MAX_KEYS", 3)
    now = [0.0]
    limiter = ratelimit.RateLimiter(5, 60, clock=lambda: now[0])
    for i in range(4):
        limiter.allow(f"name-{i}")  # four made-up usernames
    now[0] = 120.0  # all of them are now older than the window
    limiter.allow("fresh")
    assert set(limiter.calls) == {"fresh"}
