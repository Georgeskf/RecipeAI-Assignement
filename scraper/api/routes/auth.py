"""POST /auth/login (username + password -> token) and GET /auth/me."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm

from ...auth import UserStore, create_token
from ...settings import get_settings
from .. import schemas
from ..deps import DB, CurrentUser, viewer

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=schemas.Token)
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], engine: DB) -> schemas.Token:
    """Log in with a username and password (form fields). Returns a bearer token: send it as
    `Authorization: Bearer <token>`. The same wrong-credentials answer is given whether the user exists
    or not."""
    user = UserStore(engine).authenticate(form.username, form.password)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong username or password",
                            headers={"WWW-Authenticate": "Bearer"})
    s = get_settings()
    token = create_token(user.username, user.role, s.jwt_secret, s.token_ttl_minutes)
    return schemas.Token(access_token=token, expires_in=s.token_ttl_minutes * 60, username=user.username,
                         role=user.role)


@router.get("/me", response_model=schemas.Me)
def me(user: Annotated[CurrentUser, Depends(viewer)]) -> schemas.Me:
    """Who the token belongs to (the UI uses it to show the admin or the viewer view)."""
    return schemas.Me(username=user.username, role=user.role)
