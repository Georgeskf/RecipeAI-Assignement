"""What every endpoint can ask for: the database, and the logged-in user with the right role.

    @router.get("/documents", dependencies=[Depends(viewer)])     viewer or admin
    @router.post("/crawls",   dependencies=[Depends(admin)])      admin only

A request without a valid token gets 401 (not logged in); a viewer calling an admin endpoint gets 403.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.engine import Engine

from ..auth import UserStore, decode_token, role_allows
from ..db.session import get_engine
from ..settings import get_settings

# tokenUrl lets the "Authorize" button of the /docs page log in with a username and password.
# Relative on purpose: it works on :8000/docs (-> /auth/login) and on the UI's /api/docs (-> /api/auth/login).
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login", auto_error=False)


def get_db() -> Engine:
    """The database engine (tests replace it with a test database)."""
    return get_engine()


DB = Annotated[Engine, Depends(get_db)]


@dataclass(frozen=True)
class CurrentUser:
    username: str
    role: str


def current_user(engine: DB, token: Annotated[str | None, Depends(oauth2_scheme)]) -> CurrentUser:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "not authenticated or token expired",
                                 headers={"WWW-Authenticate": "Bearer"})
    if not token:
        raise unauthorized
    try:
        claims = decode_token(token, get_settings().jwt_secret)
    except jwt.InvalidTokenError:
        raise unauthorized from None
    user = UserStore(engine).get(claims["sub"])
    if user is None:                     # account deleted since the token was issued
        raise unauthorized
    return CurrentUser(user.username, user.role)   # role read from the database: a change applies at once


def require(role: str):
    def check(user: Annotated[CurrentUser, Depends(current_user)]) -> CurrentUser:
        if not role_allows(user.role, role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"this action needs the {role} role")
        return user
    return check


viewer = require("viewer")
admin = require("admin")
