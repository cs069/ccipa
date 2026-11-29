"""User management and authentication logic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.security import (
    hash_password,
    password_needs_rehash,
    validate_password_strength,
    verify_password,
)
from app.models.enums import UserRole
from app.models.user import User


class AuthenticationError(AppError):
    status_code = 401
    code = "invalid_credentials"


class AccountLockedError(AppError):
    status_code = 423
    code = "account_locked"


class WeakPasswordError(AppError):
    status_code = 422
    code = "weak_password"


def _ensure_strong(password: str) -> None:
    problems = validate_password_strength(password)
    if problems:
        raise WeakPasswordError("Password " + "; ".join(problems))


def get_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email.strip().lower()))


def get(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found")
    return user


def create_user(db: Session, *, email: str, full_name: str, password: str, role: UserRole) -> User:
    _ensure_strong(password)
    email = email.strip().lower()
    if get_by_email(db, email) is not None:
        raise ConflictError("A user with this email already exists")
    user = User(
        email=email,
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role=role,
        is_active=True,
        token_version=0,
        failed_login_attempts=0,
    )
    db.add(user)
    db.flush()
    return user


def authenticate(db: Session, email: str, password: str) -> User:
    """Verify credentials, applying lockout. Commits failure counters itself."""
    settings = get_settings()
    user = get_by_email(db, email)
    now = datetime.now(UTC)

    if user is not None and user.locked_until and user.locked_until > now:
        # Still verify to keep timing uniform, but never reveal whether it matched.
        verify_password(password, user.password_hash)
        raise AccountLockedError("Account temporarily locked due to repeated failed logins")

    ok = verify_password(password, user.password_hash if user else None)
    if user is None or not ok or not user.is_active:
        if user is not None and not ok:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= settings.max_failed_logins:
                user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
                user.failed_login_attempts = 0
            db.commit()
        raise AuthenticationError("Incorrect email or password")

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    return user


def change_password(db: Session, user: User, current: str, new: str) -> None:
    if not verify_password(current, user.password_hash):
        raise AuthenticationError("Current password is incorrect")
    if current == new:
        raise WeakPasswordError("New password must differ from the current password")
    _ensure_strong(new)
    user.password_hash = hash_password(new)
    user.password_changed_at = datetime.now(UTC)
    user.token_version += 1  # log out every other session


def revoke_sessions(user: User) -> None:
    user.token_version += 1


def count_active_admins(db: Session) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == UserRole.ADMIN, User.is_active.is_(True))
        )
        or 0
    )
