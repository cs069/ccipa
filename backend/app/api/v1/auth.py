from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import CurrentUser, DbSession, RequestMeta
from app.core import rate_limit
from app.core.config import get_settings
from app.core.security import TokenError, create_token, decode_token
from app.models.user import User
from app.schemas.auth import ChangePasswordRequest, RefreshRequest, TokenPair
from app.schemas.common import Message
from app.schemas.user import UserRead
from app.services import audit, users

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue(user: User) -> TokenPair:
    access, access_exp = create_token(
        subject=str(user.id),
        token_type="access",
        token_version=user.token_version,
        role=user.role.value,
    )
    refresh, refresh_exp = create_token(
        subject=str(user.id),
        token_type="refresh",
        token_version=user.token_version,
        role=user.role.value,
    )
    return TokenPair(
        access_token=access,
        refresh_token=refresh,
        access_expires_at=access_exp,
        refresh_expires_at=refresh_exp,
    )


def _login_rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    result = rate_limit.hit(f"login:{ip}", get_settings().login_rate_limit_per_minute, 60)
    if not result.allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many login attempts",
            headers={"Retry-After": str(result.reset_in or 1)},
        )


@router.post("/login", response_model=TokenPair, dependencies=[Depends(_login_rate_limit)])
def login(
    db: DbSession, meta: RequestMeta, form: Annotated[OAuth2PasswordRequestForm, Depends()]
) -> TokenPair:
    """OAuth2 password flow. `username` is the user's email address."""
    try:
        user = users.authenticate(db, form.username, form.password)
    except users.AuthenticationError:
        audit.record(
            db, "auth.login_failed", details={"email": form.username.lower()[:320]}, **meta
        )
        db.commit()
        raise
    except users.AccountLockedError:
        audit.record(
            db, "auth.login_locked", details={"email": form.username.lower()[:320]}, **meta
        )
        db.commit()
        raise
    audit.record(
        db, "auth.login_success", actor=user, entity_type="user", entity_id=user.id, **meta
    )
    db.commit()
    return _issue(user)


@router.post("/refresh", response_model=TokenPair)
def refresh(db: DbSession, body: RefreshRequest) -> TokenPair:
    error = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Invalid refresh token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = decode_token(body.refresh_token, "refresh")
        user = db.get(User, int(payload["sub"]))
    except (TokenError, ValueError, KeyError):
        raise error from None
    if user is None or not user.is_active or user.token_version != payload.get("ver"):
        raise error
    return _issue(user)


@router.post("/logout", response_model=Message)
def logout(db: DbSession, user: CurrentUser, meta: RequestMeta) -> Message:
    """Revokes every access and refresh token for the current user."""
    users.revoke_sessions(user)
    audit.record(db, "auth.logout", actor=user, entity_type="user", entity_id=user.id, **meta)
    db.commit()
    return Message(message="Logged out")


@router.get("/me", response_model=UserRead)
def me(user: CurrentUser) -> User:
    return user


@router.post("/change-password", response_model=TokenPair)
def change_password(
    db: DbSession, user: CurrentUser, meta: RequestMeta, body: ChangePasswordRequest
) -> TokenPair:
    users.change_password(db, user, body.current_password, body.new_password)
    audit.record(
        db, "auth.password_changed", actor=user, entity_type="user", entity_id=user.id, **meta
    )
    db.commit()
    return _issue(user)
