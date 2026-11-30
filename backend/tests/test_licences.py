from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Licence
from tests.conftest import create_creator, create_source

PDF = b"%PDF-1.7\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"
NOW = datetime.now(UTC)


@pytest.fixture
def creator(client: TestClient, editor_headers) -> dict:
    return create_creator(client, editor_headers)


def _licence_body(creator_id: int, **overrides) -> dict:
    body = {
        "creator_id": creator_id,
        "reference": "AGR-2026-001",
        "licence_type": "written_agreement",
        "valid_from": (NOW - timedelta(days=1)).isoformat(),
        "expires_at": (NOW + timedelta(days=365)).isoformat(),
        "allow_translation": True,
        "allow_editing": True,
        "allow_derivative_works": True,
        "allow_youtube": True,
        "allow_facebook": True,
        "territories_allowed": ["worldwide"],
        "attribution_required": True,
        "attribution_text": "Original video by 科学实验室 (Science Lab), used with permission.",
    }
    body.update(overrides)
    return body


def _create(client, headers, creator_id, **overrides) -> dict:
    resp = client.post(
        "/api/v1/licences", json=_licence_body(creator_id, **overrides), headers=headers
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _upload(client, headers, licence_id, data=PDF, name="agreement.pdf"):
    return client.post(
        f"/api/v1/licences/{licence_id}/evidence",
        headers=headers,
        files={"file": (name, data, "application/octet-stream")},
    )


def _verified(client, headers, creator_id, **overrides) -> dict:
    lic = _create(client, headers, creator_id, **overrides)
    assert _upload(client, headers, lic["id"]).status_code == 200
    resp = client.post(f"/api/v1/licences/{lic['id']}/verify", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_new_licence_is_pending_and_normalised(client: TestClient, rights_headers, creator) -> None:
    lic = _create(client, rights_headers, creator["id"])
    assert lic["status"] == "PENDING"
    assert lic["territories_allowed"] == ["WORLDWIDE"]
    assert lic["allow_commercial_use"] is False  # not granted -> stays denied
    assert lic["has_evidence"] is False


def test_only_rights_managers_manage_licences(
    client: TestClient, editor_headers, viewer_headers, creator
) -> None:
    for headers in (editor_headers, viewer_headers):
        resp = client.post("/api/v1/licences", json=_licence_body(creator["id"]), headers=headers)
        assert resp.status_code == 403


def test_full_verification_flow_with_evidence(
    client: TestClient, db: Session, rights_headers, creator
) -> None:
    lic = _verified(client, rights_headers, creator["id"])
    assert lic["status"] == "VERIFIED" and lic["verified_at"] is not None
    assert lic["has_evidence"] and len(lic["evidence_sha256"]) == 64
    dl = client.get(f"/api/v1/licences/{lic['id']}/evidence", headers=rights_headers)
    assert dl.status_code == 200 and dl.content == PDF
    assert dl.headers["content-type"] == "application/pdf"
    assert "attachment" in dl.headers["content-disposition"]
    actions = set(db.scalars(select(AuditLog.action)).all())
    assert {
        "licence.created",
        "licence.evidence_uploaded",
        "licence.verified",
        "licence.evidence_downloaded",
    } <= actions
    c = client.get(f"/api/v1/creators/{creator['id']}", headers=rights_headers).json()
    assert c["verified_licence_count"] == 1


def test_cannot_verify_without_evidence(client: TestClient, rights_headers, creator) -> None:
    lic = _create(client, rights_headers, creator["id"])
    resp = client.post(f"/api/v1/licences/{lic['id']}/verify", headers=rights_headers)
    assert resp.status_code == 422
    assert "evidence" in resp.json()["error"]["message"]


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"territories_allowed": []}, "territory"),
        ({"attribution_text": None}, "attribution"),
        ({"allow_youtube": False, "allow_facebook": False}, "YouTube nor Facebook"),
        (
            {
                "valid_from": (NOW - timedelta(days=30)).isoformat(),
                "expires_at": (NOW - timedelta(days=1)).isoformat(),
            },
            "expired",
        ),
    ],
)
def test_cannot_verify_incomplete_licence(
    client: TestClient, rights_headers, creator, overrides, expected
) -> None:
    lic = _create(client, rights_headers, creator["id"], **overrides)
    _upload(client, rights_headers, lic["id"])
    resp = client.post(f"/api/v1/licences/{lic['id']}/verify", headers=rights_headers)
    assert resp.status_code == 422
    assert expected in resp.json()["error"]["message"]


def test_changing_terms_of_verified_licence_requires_reverification(
    client: TestClient, rights_headers, creator
) -> None:
    lic = _verified(client, rights_headers, creator["id"])
    # A cosmetic change keeps it verified ...
    r = client.patch(
        f"/api/v1/licences/{lic['id']}",
        json={"evidence_notes": "Scanned copy"},
        headers=rights_headers,
    )
    assert r.json()["status"] == "VERIFIED"
    # ... a change to what it permits does not.
    r = client.patch(
        f"/api/v1/licences/{lic['id']}",
        json={"territories_allowed": ["IN", "US"]},
        headers=rights_headers,
    )
    assert r.status_code == 200
    assert r.json()["status"] == "PENDING" and r.json()["verified_at"] is None


def test_replacing_evidence_requires_reverification(
    client: TestClient, rights_headers, creator
) -> None:
    lic = _verified(client, rights_headers, creator["id"])
    r = _upload(
        client,
        rights_headers,
        lic["id"],
        data=b"From: creator\n\nYou may use it.\n",
        name="permission.eml",
    )
    assert r.status_code == 200 and r.json()["status"] == "PENDING"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"MZ\x90\x00\x03\x00\x00\x00 fake exe",
        b"\x00\x01\x02binary",
        b"%PDF-" + b"x" * (10 * 1024 * 1024),
    ],
)
def test_invalid_evidence_files_rejected(client: TestClient, rights_headers, creator, data) -> None:
    lic = _create(client, rights_headers, creator["id"])
    resp = _upload(client, rights_headers, lic["id"], data=data, name="agreement.pdf")
    assert resp.status_code in (413, 422), resp.text


def test_revoke_is_permanent(client: TestClient, db: Session, rights_headers, creator) -> None:
    lic = _verified(client, rights_headers, creator["id"])
    assert (
        client.post(
            f"/api/v1/licences/{lic['id']}/revoke", json={"reason": "no"}, headers=rights_headers
        ).status_code
        == 422
    )  # reason too short
    r = client.post(
        f"/api/v1/licences/{lic['id']}/revoke",
        json={"reason": "Creator withdrew permission by e-mail"},
        headers=rights_headers,
    )
    assert r.status_code == 200
    assert r.json()["status"] == "REVOKED" and r.json()["revoked_at"] is not None
    for call in (
        lambda: client.patch(
            f"/api/v1/licences/{lic['id']}", json={"allow_youtube": True}, headers=rights_headers
        ),
        lambda: client.post(f"/api/v1/licences/{lic['id']}/verify", headers=rights_headers),
        lambda: _upload(client, rights_headers, lic["id"]),
        lambda: client.post(f"/api/v1/licences/{lic['id']}/reopen", headers=rights_headers),
    ):
        assert call().status_code == 409
    assert db.get(Licence, lic["id"]).status.value == "REVOKED"


def test_block_and_reopen(client: TestClient, rights_headers, creator) -> None:
    lic = _create(client, rights_headers, creator["id"])
    r = client.post(
        f"/api/v1/licences/{lic['id']}/block",
        json={"reason": "Signature missing on agreement"},
        headers=rights_headers,
    )
    assert r.json()["status"] == "BLOCKED"
    assert (
        client.post(f"/api/v1/licences/{lic['id']}/verify", headers=rights_headers).status_code
        == 409
    )
    r = client.post(f"/api/v1/licences/{lic['id']}/reopen", headers=rights_headers)
    assert r.json()["status"] == "PENDING"


def test_licence_scope_must_match_creator(
    client: TestClient, editor_headers, rights_headers, creator
) -> None:
    other = create_creator(client, editor_headers, name="Other", platform_handle="other")
    other_source = create_source(
        client, editor_headers, other["id"], url="https://other.example.cn/feed.xml"
    )
    resp = client.post(
        "/api/v1/licences",
        headers=rights_headers,
        json=_licence_body(creator["id"], source_id=other_source["id"]),
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "scope_mismatch"


def test_invalid_licence_input(client: TestClient, rights_headers, creator) -> None:
    for overrides in (
        {"territories_allowed": ["India"]},
        {"territories_excluded": ["WORLDWIDE"]},
        {"expires_at": (NOW - timedelta(days=5)).isoformat()},
        {"valid_from": "2026-01-01T00:00:00"},  # no timezone
        {"licence_type": "assumed_public"},
    ):
        resp = client.post(
            "/api/v1/licences",
            json=_licence_body(creator["id"], **overrides),
            headers=rights_headers,
        )
        assert resp.status_code == 422, overrides


def test_status_cannot_be_set_directly(client: TestClient, rights_headers, creator) -> None:
    lic = _create(client, rights_headers, creator["id"], status="VERIFIED")
    assert lic["status"] == "PENDING"
    r = client.patch(
        f"/api/v1/licences/{lic['id']}", json={"status": "VERIFIED"}, headers=rights_headers
    )
    assert r.json()["status"] == "PENDING"


def test_list_expiring_licences(client: TestClient, rights_headers, creator) -> None:
    _create(client, rights_headers, creator["id"])
    _create(
        client,
        rights_headers,
        creator["id"],
        reference="SOON",
        expires_at=(NOW + timedelta(days=10)).isoformat(),
    )
    r = client.get("/api/v1/licences?expiring_within_days=30", headers=rights_headers).json()
    assert [x["reference"] for x in r["items"]] == ["SOON"]
    r = client.get("/api/v1/licences?status=PENDING", headers=rights_headers).json()
    assert r["total"] == 2


def test_viewer_cannot_download_evidence(
    client: TestClient, rights_headers, viewer_headers, creator
) -> None:
    lic = _create(client, rights_headers, creator["id"])
    _upload(client, rights_headers, lic["id"])
    assert client.get(f"/api/v1/licences/{lic['id']}", headers=viewer_headers).status_code == 200
    assert (
        client.get(f"/api/v1/licences/{lic['id']}/evidence", headers=viewer_headers).status_code
        == 403
    )
