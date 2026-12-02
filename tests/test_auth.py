"""Passwords, login tokens and roles (Task 5). No database needed, except the last test."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from scraper.auth import (
    UserStore,
    create_token,
    decode_token,
    hash_password,
    role_allows,
    verify_password,
)

SECRET = "test-secret-that-is-long-enough-for-hs256"


def test_password_hash_is_salted_and_verifies():
    first, second = hash_password("s3cret"), hash_password("s3cret")
    assert first != second                       # different random salt each time
    assert "s3cret" not in first
    assert verify_password("s3cret", first) and verify_password("s3cret", second)


def test_wrong_or_malformed_password_hash_is_rejected():
    stored = hash_password("s3cret")
    assert not verify_password("S3cret", stored)
    assert not verify_password("s3cret", "plain-text")
    assert not verify_password("s3cret", "md5$abc$def")


def test_token_round_trip():
    token = create_token("alice", "viewer", SECRET, ttl_minutes=5)
    claims = decode_token(token, SECRET)
    assert claims["sub"] == "alice" and claims["role"] == "viewer"


def test_expired_token_is_rejected():
    token = create_token("alice", "admin", SECRET, ttl_minutes=5, now=datetime.now(UTC) - timedelta(hours=1))
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_token(token, SECRET)


def test_token_signed_with_another_secret_or_edited_is_rejected():
    token = create_token("alice", "viewer", SECRET, ttl_minutes=5)
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(token, "another-secret-that-is-long-enough-too")
    forged = jwt.encode({"sub": "alice", "role": "admin", "exp": datetime.now(UTC) + timedelta(minutes=5)},
                        "guessed-secret-that-is-long-enough-too", algorithm="HS256")
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(forged, SECRET)


def test_admin_can_do_everything_a_viewer_can():
    assert role_allows("admin", "admin") and role_allows("admin", "viewer")
    assert role_allows("viewer", "viewer")
    assert not role_allows("viewer", "admin")


@pytest.mark.integration
def test_user_store_saves_and_authenticates(db_engine):
    users = UserStore(db_engine)
    users.save("alice", "first", "viewer")
    users.save("alice", "second", "admin")          # saving again updates, never duplicates
    assert users.authenticate("alice", "first") is None
    user = users.authenticate("alice", "second")
    assert user is not None and user.role == "admin"
    assert users.authenticate("nobody", "second") is None
    with pytest.raises(ValueError):
        users.save("bob", "pw", "superuser")
