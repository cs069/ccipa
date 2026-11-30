"""Shared FastAPI dependencies: DB session, current user, role checks."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import TokenError, decode_token
from app.models.enums import UserRole
from app.models.user import User

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl=f"{get_settings().api_v1_prefix}/auth/login", auto_error=False
)

DbSession = Annotated[Session, Depends(get_db)]

_CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(db: DbSession, token: Annotated[str | None, Depends(oauth2_scheme)]) -> User:
    if not token:
        raise _CREDENTIALS_ERROR
    try:
        payload = decode_token(token, "access")
        user_id = int(payload["sub"])
    except (TokenError, ValueError, KeyError):
        raise _CREDENTIALS_ERROR from None
    user = db.get(User, user_id)
    if user is None or not user.is_active or user.token_version != payload.get("ver"):
        raise _CREDENTIALS_ERROR
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]

# Role hierarchy for generic checks. RIGHTS_MANAGER is not "above" EDITOR: it is a
# separate duty, so endpoints name the roles they accept explicitly.
ALL_ROLES = frozenset(UserRole)


def require_roles(*roles: UserRole) -> Callable[[User], User]:
    allowed = frozenset(roles) | {UserRole.ADMIN}

    def _check(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")
        return user

    return _check


AdminUser = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
# Sources, manual video registration and (later) content production.
EditorUser = Annotated[User, Depends(require_roles(UserRole.EDITOR))]
# Creator records hold permission contacts, so both editors and rights managers maintain them.
CreatorManager = Annotated[User, Depends(require_roles(UserRole.EDITOR, UserRole.RIGHTS_MANAGER))]
# Licences and every rights decision.
RightsManager = Annotated[User, Depends(require_roles(UserRole.RIGHTS_MANAGER))]


def request_meta(request: Request) -> dict[str, str | None]:
    return {
        "ip_address": request.client.host if request.client else None,
        "user_agent": request.headers.get("user-agent"),
    }


RequestMeta = Annotated[dict[str, str | None], Depends(request_meta)]
