from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog
from tests.conftest import create_creator, create_source


def test_creator_registration(client: TestClient, db: Session, editor_headers) -> None:
    creator = create_creator(client, editor_headers)
    assert creator["name_zh"] == "科学实验室"
    assert creator["country_code"] == "CN"
    assert creator["is_active"] is True
    assert creator["source_count"] == 0 and creator["verified_licence_count"] == 0
    log = db.scalar(select(AuditLog).where(AuditLog.action == "creator.created"))
    assert log is not None and log.entity_id == str(creator["id"])


def test_rights_manager_can_register_creator(client: TestClient, rights_headers) -> None:
    create_creator(client, rights_headers)


def test_viewer_cannot_register_creator(client: TestClient, viewer_headers) -> None:
    resp = client.post("/api/v1/creators", json={"name": "X"}, headers=viewer_headers)
    assert resp.status_code == 403


def test_viewer_can_read_creators(client: TestClient, editor_headers, viewer_headers) -> None:
    create_creator(client, editor_headers)
    resp = client.get("/api/v1/creators", headers=viewer_headers)
    assert resp.status_code == 200 and resp.json()["total"] == 1


def test_duplicate_platform_handle_rejected(client: TestClient, editor_headers) -> None:
    create_creator(client, editor_headers)
    resp = client.post(
        "/api/v1/creators",
        headers=editor_headers,
        json={"name": "Copy", "home_platform": "bilibili", "platform_handle": "sciencelab"},
    )
    assert resp.status_code == 409


def test_invalid_creator_fields_rejected(client: TestClient, editor_headers) -> None:
    for bad in (
        {"name": "X", "country_code": "China"},
        {"name": "X", "website_url": "javascript:alert(1)"},
        {"name": "X", "website_url": "http://192.168.1.5/"},
        {"name": "X", "contact_email": "not-an-email"},
        {"name": "X", "reliability_score": 1.5},
        {"name": ""},
    ):
        resp = client.post("/api/v1/creators", json=bad, headers=editor_headers)
        assert resp.status_code == 422, bad


def test_search_and_filter(client: TestClient, editor_headers) -> None:
    create_creator(client, editor_headers)
    create_creator(client, editor_headers, name="Space Facts", name_zh="太空", platform_handle="sf")
    resp = client.get("/api/v1/creators?q=太空", headers=editor_headers)
    assert [c["name"] for c in resp.json()["items"]] == ["Space Facts"]
    # LIKE wildcards in the query are treated literally.
    assert client.get("/api/v1/creators?q=%25", headers=editor_headers).json()["total"] == 0


def test_update_and_deactivate_cascades_to_sources(client: TestClient, editor_headers) -> None:
    creator = create_creator(client, editor_headers)
    source = create_source(client, editor_headers, creator["id"])
    resp = client.patch(
        f"/api/v1/creators/{creator['id']}",
        json={"is_active": False, "notes": "Paused"},
        headers=editor_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False and resp.json()["source_count"] == 1
    src = client.get(f"/api/v1/sources/{source['id']}", headers=editor_headers).json()
    assert src["is_active"] is False
    # And a source cannot be re-activated while its creator is inactive.
    resp = client.patch(
        f"/api/v1/sources/{source['id']}", json={"is_active": True}, headers=editor_headers
    )
    assert resp.status_code == 400


def test_unknown_creator_404(client: TestClient, editor_headers) -> None:
    assert client.get("/api/v1/creators/999", headers=editor_headers).status_code == 404
