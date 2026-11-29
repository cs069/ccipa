from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AuditLog, User
from app.models.enums import UserRole
from tests.conftest import STRONG_PASSWORD, auth_header, login, make_user


def test_login_success_returns_tokens_and_audits(client: TestClient, db: Session) -> None:
    make_user(db, "Ed@Example.com", UserRole.EDITOR)
    tokens = login(client, "ed@example.com")
    assert tokens["token_type"] == "bearer"
    me = client.get("/api/v1/auth/me", headers=auth_header(tokens))
    assert me.status_code == 200
    assert me.json()["email"] == "ed@example.com"
    assert me.json()["role"] == "editor"
    assert "password_hash" not in me.json()
    actions = db.scalars(select(AuditLog.action)).all()
    assert "auth.login_success" in actions


def test_login_wrong_password(client: TestClient, db: Session) -> None:
    make_user(db, "a@example.com")
    resp = client.post("/api/v1/auth/login", data={"username": "a@example.com", "password": "nope"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_credentials"


def test_login_unknown_user_same_error(client: TestClient) -> None:
    resp = client.post("/api/v1/auth/login", data={"username": "x@example.com", "password": "nope"})
    assert resp.status_code == 401
    assert resp.json()["error"]["message"] == "Incorrect email or password"


def test_account_lockout_after_repeated_failures(client: TestClient, db: Session) -> None:
    make_user(db, "lock@example.com")
    for _ in range(get_settings().max_failed_logins):
        client.post("/api/v1/auth/login", data={"username": "lock@example.com", "password": "bad"})
    resp = client.post(
        "/api/v1/auth/login", data={"username": "lock@example.com", "password": STRONG_PASSWORD}
    )
    assert resp.status_code == 423
    db.expire_all()
    user = db.scalar(select(User).where(User.email == "lock@example.com"))
    assert user.locked_until is not None


def test_inactive_user_cannot_login(client: TestClient, db: Session) -> None:
    user = make_user(db, "off@example.com")
    user.is_active = False
    db.commit()
    resp = client.post(
        "/api/v1/auth/login", data={"username": "off@example.com", "password": STRONG_PASSWORD}
    )
    assert resp.status_code == 401


def test_me_requires_token(client: TestClient) -> None:
    resp = client.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"


def test_tampered_and_expired_tokens_rejected(client: TestClient, db: Session) -> None:
    user = make_user(db, "t@example.com")
    s = get_settings()
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": str(user.id),
            "type": "access",
            "ver": 0,
            "role": "viewer",
            "iat": now - timedelta(hours=2),
            "exp": now - timedelta(hours=1),
            "iss": s.app_name,
        },
        s.secret_key,
        algorithm=s.jwt_algorithm,
    )
    forged = jwt.encode(
        {
            "sub": str(user.id),
            "type": "access",
            "ver": 0,
            "role": "admin",
            "iat": now,
            "exp": now + timedelta(hours=1),
            "iss": s.app_name,
        },
        "wrong-key-wrong-key-wrong-key-wrong-key",
        algorithm="HS256",
    )
    for tok in (expired, forged, "garbage"):
        assert (
            client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code
            == 401
        )


def test_refresh_flow_and_token_type_enforced(client: TestClient, db: Session) -> None:
    make_user(db, "r@example.com")
    tokens = login(client, "r@example.com")
    # An access token must not be usable as a refresh token, and vice versa.
    bad = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert bad.status_code == 401
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['refresh_token']}"}
        ).status_code
        == 401
    )
    good = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert good.status_code == 200
    assert client.get("/api/v1/auth/me", headers=auth_header(good.json())).status_code == 200


def test_logout_revokes_all_tokens(client: TestClient, db: Session) -> None:
    make_user(db, "lo@example.com")
    tokens = login(client, "lo@example.com")
    assert client.post("/api/v1/auth/logout", headers=auth_header(tokens)).status_code == 200
    assert client.get("/api/v1/auth/me", headers=auth_header(tokens)).status_code == 401
    resp = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 401


def test_change_password(client: TestClient, db: Session) -> None:
    make_user(db, "cp@example.com")
    tokens = login(client, "cp@example.com")
    weak = client.post(
        "/api/v1/auth/change-password",
        headers=auth_header(tokens),
        json={"current_password": STRONG_PASSWORD, "new_password": "short"},
    )
    assert weak.status_code == 422
    assert weak.json()["error"]["code"] == "weak_password"
    wrong = client.post(
        "/api/v1/auth/change-password",
        headers=auth_header(tokens),
        json={"current_password": "nope", "new_password": "Another-Strong-99x"},
    )
    assert wrong.status_code == 401
    ok = client.post(
        "/api/v1/auth/change-password",
        headers=auth_header(tokens),
        json={"current_password": STRONG_PASSWORD, "new_password": "Another-Strong-99x"},
    )
    assert ok.status_code == 200
    # Old tokens are revoked; new ones work; new password works.
    assert client.get("/api/v1/auth/me", headers=auth_header(tokens)).status_code == 401
    assert client.get("/api/v1/auth/me", headers=auth_header(ok.json())).status_code == 200
    login(client, "cp@example.com", "Another-Strong-99x")


def test_password_stored_as_argon2_hash(db: Session) -> None:
    user = make_user(db, "h@example.com")
    assert user.password_hash.startswith("$argon2id$")
    assert STRONG_PASSWORD not in user.password_hash
