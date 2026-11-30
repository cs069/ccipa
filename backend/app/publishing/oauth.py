"""Signed, short-lived OAuth `state` values (CSRF protection for the OAuth callback)."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import get_settings

STATE_TTL = timedelta(minutes=10)


class StateError(Exception):
    pass


def make_state(user_id: int, platform: str) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "plt": platform,
        "typ": "oauth_state",
        "iat": now,
        "exp": now + STATE_TTL,
        "n": secrets.token_urlsafe(12),
    }
    return jwt.encode(payload, s.secret_key, algorithm=s.jwt_algorithm)


def read_state(state: str, platform: str) -> int:
    s = get_settings()
    try:
        data = jwt.decode(
            state,
            s.secret_key,
            algorithms=[s.jwt_algorithm],
            options={"require": ["exp", "sub", "typ", "plt"]},
        )
    except jwt.PyJWTError as exc:
        raise StateError("invalid or expired OAuth state") from exc
    if data.get("typ") != "oauth_state" or data.get("plt") != platform:
        raise StateError("OAuth state does not match this platform")
    return int(data["sub"])
