from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog
from app.models.enums import UserRole
from tests.conftest import auth_header, login, make_user

NEW_USER = {
    "email": "New@Example.com",
    "full_name": "New Person",
    "password": "Strong-Password-123",
    "role": "rights_manager",
}


def test_admin_creates_user(client: TestClient, db: Session, admin_headers) -> None:
    resp = client.post("/api/v1/users", json=NEW_USER, headers=admin_headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["email"] == "new@example.com"
    assert body["role"] == "rights_manager"
    assert "password" not in body and "password_hash" not in body
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "user.created"))
    assert entry is not None and entry.actor_user_id is not None
    login(client, "new@example.com", NEW_USER["password"])


def test_duplicate_email_conflict(client: TestClient, admin_headers) -> None:
    assert client.post("/api/v1/users", json=NEW_USER, headers=admin_headers).status_code == 201
    resp = client.post(
        "/api/v1/users", json={**NEW_USER, "email": "new@EXAMPLE.com"}, headers=admin_headers
    )
    assert resp.status_code == 409


def test_weak_password_rejected(client: TestClient, admin_headers) -> None:
    resp = client.post(
        "/api/v1/users", json={**NEW_USER, "password": "password"}, headers=admin_headers
    )
    assert resp.status_code == 422


def test_non_admin_forbidden(client: TestClient, db: Session) -> None:
    for i, role in enumerate([UserRole.EDITOR, UserRole.RIGHTS_MANAGER, UserRole.VIEWER]):
        make_user(db, f"u{i}@example.com", role)
        headers = auth_header(login(client, f"u{i}@example.com"))
        assert client.get("/api/v1/users", headers=headers).status_code == 403
        assert client.post("/api/v1/users", json=NEW_USER, headers=headers).status_code == 403


def test_list_users_paginates(client: TestClient, db: Session, admin_headers) -> None:
    for i in range(3):
        make_user(db, f"p{i}@example.com")
    resp = client.get("/api/v1/users?limit=2&offset=0", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["total"] == 4 and len(resp.json()["items"]) == 2


def test_cannot_remove_last_admin(client: TestClient, admin, admin_headers) -> None:
    resp = client.patch(f"/api/v1/users/{admin.id}", json={"role": "editor"}, headers=admin_headers)
    assert resp.status_code == 409
    resp = client.patch(
        f"/api/v1/users/{admin.id}", json={"is_active": False}, headers=admin_headers
    )
    assert resp.status_code == 409


def test_disabling_user_revokes_their_tokens(
    client: TestClient, db: Session, admin_headers
) -> None:
    user = make_user(db, "v@example.com", UserRole.EDITOR)
    tokens = login(client, "v@example.com")
    resp = client.patch(
        f"/api/v1/users/{user.id}", json={"is_active": False}, headers=admin_headers
    )
    assert resp.status_code == 200
    assert client.get("/api/v1/auth/me", headers=auth_header(tokens)).status_code == 401


def test_unknown_user_404(client: TestClient, admin_headers) -> None:
    resp = client.get("/api/v1/users/9999", headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"
