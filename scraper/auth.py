"""API accounts, passwords and login tokens (Task 5).

Two roles:
    viewer  read-only: crawls, pages, documents, search
    admin   everything a viewer can do, plus starting crawls and retrying failed jobs

Passwords are stored as scrypt hashes (Python standard library, a memory-hard function made for
passwords), each with its own random salt; the plain password is never stored.

After a successful login the API returns a JWT: a small JSON object {username, role, expiry} signed with
JWT_SECRET (HMAC-SHA256). The client sends it back in the `Authorization: Bearer ...` header; the API
checks the signature and the expiry, so no session has to be stored on the server and any number of
API containers can check a token.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from .db.models import User
from .db.session import session_scope

ROLES = ("admin", "viewer")
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}   # about 16 MB of memory and ~50 ms per check
_ALGORITHM = "HS256"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def hash_password(password: str) -> str:
    """'scrypt$<salt>$<hash>' (base64)."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, salt, digest = stored.split("$")
        if algorithm != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), **_SCRYPT)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)       # constant time: no timing hints


def create_token(username: str, role: str, secret: str, ttl_minutes: int,
                 now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    payload = {"sub": username, "role": role, "iat": now, "exp": now + timedelta(minutes=ttl_minutes)}
    return jwt.encode(payload, secret, algorithm=_ALGORITHM)


def decode_token(token: str, secret: str) -> dict:
    """The token's content. Raises jwt.InvalidTokenError if it was changed, signed with another secret,
    or has expired."""
    return jwt.decode(token, secret, algorithms=[_ALGORITHM], options={"require": ["sub", "role", "exp"]})


def role_allows(role: str, required: str) -> bool:
    """Admins may call every viewer endpoint too."""
    return role == "admin" or role == required


class UserStore:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine

    def get(self, username: str) -> User | None:
        with session_scope(self.engine) as s:
            return s.scalar(select(User).where(User.username == username))

    def authenticate(self, username: str, password: str) -> User | None:
        user = self.get(username)
        if user is None:
            verify_password(password, hash_password("not-a-user"))   # same work: no hint that it's missing
            return None
        return user if verify_password(password, user.password_hash) else None

    def save(self, username: str, password: str, role: str) -> None:
        """Create the account, or set its password and role if it exists (idempotent)."""
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        if not username or not password:
            raise ValueError("username and password are required")
        stmt = insert(User).values(username=username, password_hash=hash_password(password), role=role,
                                   created_at=datetime.now(UTC))
        with session_scope(self.engine) as s:
            s.execute(stmt.on_conflict_do_update(index_elements=[User.username],
                                                 set_={"password_hash": stmt.excluded.password_hash,
                                                       "role": stmt.excluded.role}))
