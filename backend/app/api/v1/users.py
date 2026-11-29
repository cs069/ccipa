from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select

from app.api.deps import AdminUser, DbSession, RequestMeta
from app.core.errors import ConflictError
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.common import Page
from app.schemas.user import UserCreate, UserRead, UserUpdate
from app.services import audit, users

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=Page[UserRead])
def list_users(
    db: DbSession,
    _: AdminUser,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[UserRead]:
    total = db.scalar(select(func.count()).select_from(User)) or 0
    rows = db.scalars(select(User).order_by(User.id).limit(limit).offset(offset)).all()
    return Page(
        items=[UserRead.model_validate(u) for u in rows], total=total, limit=limit, offset=offset
    )


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(db: DbSession, admin: AdminUser, meta: RequestMeta, body: UserCreate) -> User:
    user = users.create_user(
        db, email=body.email, full_name=body.full_name, password=body.password, role=body.role
    )
    audit.record(
        db,
        "user.created",
        actor=admin,
        entity_type="user",
        entity_id=user.id,
        details={"email": user.email, "role": user.role.value},
        **meta,
    )
    db.commit()
    return user


@router.get("/{user_id}", response_model=UserRead)
def get_user(db: DbSession, _: AdminUser, user_id: int) -> User:
    return users.get(db, user_id)


@router.patch("/{user_id}", response_model=UserRead)
def update_user(
    db: DbSession, admin: AdminUser, meta: RequestMeta, user_id: int, body: UserUpdate
) -> User:
    user = users.get(db, user_id)
    changes = body.model_dump(exclude_unset=True)
    demoting = "role" in changes and changes["role"] != UserRole.ADMIN
    disabling = changes.get("is_active") is False
    if user.role == UserRole.ADMIN and user.is_active and (demoting or disabling):
        if users.count_active_admins(db) <= 1:
            raise ConflictError("Cannot demote or disable the last active administrator")
    for field, value in changes.items():
        setattr(user, field, value)
    if demoting or disabling:
        users.revoke_sessions(user)
    audit.record(
        db,
        "user.updated",
        actor=admin,
        entity_type="user",
        entity_id=user.id,
        details={k: getattr(v, "value", v) for k, v in changes.items()},
        **meta,
    )
    db.commit()
    return user
