from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Content, PublishingJob, SourceVideo, TakedownAction
from app.models.enums import (
    ContentStatus,
    Platform,
    PublishingJobStatus,
    PublishTarget,
    SourceVideoStatus,
    TakedownActionType,
)
from app.rights import takedown
from tests.pipeline_helpers import (
    FakeTakedownClient,
    add_licence,
    make_account,
    make_content,
    make_creator_source,
    make_job,
    make_video,
)


@pytest.fixture
def yt_client():
    fake = FakeTakedownClient()
    takedown.register_client(Platform.YOUTUBE, fake)
    yield fake
    takedown.register_client(Platform.YOUTUBE, None)


@pytest.fixture
def world(db: Session):
    creator, source = make_creator_source(db)
    add_licence(db, creator)
    video = make_video(db, source, "P1", SourceVideoStatus.PRODUCED)
    content = make_content(db, video, ContentStatus.PUBLISHED)
    acct = make_account(db, Platform.YOUTUBE)
    live = make_job(db, content, acct, PublishTarget.YOUTUBE_SHORT)
    queued = make_job(db, content, acct, PublishTarget.YOUTUBE_LONG, PublishingJobStatus.SCHEDULED)
    waiting = make_video(db, source, "W1", SourceVideoStatus.ELIGIBLE)
    return {"video": video, "content": content, "live": live, "queued": queued, "waiting": waiting}


def _complaint(client, headers, **overrides):
    body = {
        "complainant_name": "Rights Holder Ltd",
        "complainant_email": "legal@holder.example",
        "received_via": "email",
        "claim_details": "This video uses our footage without a licence.",
        **overrides,
    }
    return client.post("/api/v1/complaints", json=body, headers=headers)


def test_complaint_blocks_queued_publishing_immediately(
    client: TestClient, db: Session, world, rights_headers, yt_client
) -> None:
    r = _complaint(client, rights_headers, content_id=world["content"].id)
    assert r.status_code == 201 and r.json()["status"] == "open"
    assert r.json()["source_video_id"] == world["video"].id  # linked automatically
    db.expire_all()
    assert db.get(PublishingJob, world["queued"].id).status == PublishingJobStatus.BLOCKED
    # Not an emergency: the live upload stays until a person decides.
    assert db.get(PublishingJob, world["live"].id).status == PublishingJobStatus.PUBLISHED
    assert yt_client.calls == []


def test_emergency_complaint_makes_live_uploads_private(
    client: TestClient, db: Session, world, rights_headers, yt_client
) -> None:
    r = _complaint(client, rights_headers, content_id=world["content"].id, emergency=True)
    assert r.status_code == 201
    db.expire_all()
    assert db.get(PublishingJob, world["live"].id).status == PublishingJobStatus.TAKEN_DOWN
    assert yt_client.calls == [("make_private", world["live"].id)]


def test_complaint_on_unproduced_video_blocks_it(
    client: TestClient, db: Session, world, rights_headers
) -> None:
    _complaint(client, rights_headers, source_video_id=world["waiting"].id)
    db.expire_all()
    v = db.get(SourceVideo, world["waiting"].id)
    assert v.status == SourceVideoStatus.RIGHTS_BLOCKED


def test_uphold_with_delete(
    client: TestClient, db: Session, world, rights_headers, yt_client
) -> None:
    cid = _complaint(client, rights_headers, content_id=world["content"].id).json()["id"]
    assert (
        client.post(f"/api/v1/complaints/{cid}/review", headers=rights_headers).status_code == 200
    )
    r = client.post(
        f"/api/v1/complaints/{cid}/uphold",
        headers=rights_headers,
        json={"notes": "Claim verified with the creator", "delete_uploads": True},
    )
    assert r.status_code == 200
    db.expire_all()
    assert db.get(Content, world["content"].id).status == ContentStatus.TAKEN_DOWN
    actions = {a.action for a in db.scalars(select(TakedownAction))}
    assert actions == {TakedownActionType.MAKE_PRIVATE, TakedownActionType.DELETE}
    assert ("delete", world["live"].id) in yt_client.calls
    again = client.post(
        f"/api/v1/complaints/{cid}/uphold",
        headers=rights_headers,
        json={"notes": "again please", "delete_uploads": False},
    )
    assert again.status_code == 409


def test_reject_returns_video_to_pipeline(
    client: TestClient, db: Session, world, rights_headers
) -> None:
    cid = _complaint(client, rights_headers, source_video_id=world["waiting"].id).json()["id"]
    r = client.post(
        f"/api/v1/complaints/{cid}/reject",
        headers=rights_headers,
        json={"notes": "Complainant has no rights in this work"},
    )
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    db.expire_all()
    assert db.get(SourceVideo, world["waiting"].id).status == SourceVideoStatus.ANALYSED


def test_complaint_validation_and_roles(
    client: TestClient, world, rights_headers, editor_headers, viewer_headers
) -> None:
    assert _complaint(client, rights_headers).status_code == 422  # no target
    assert _complaint(client, rights_headers, source_video_id=9999).status_code == 404
    assert (
        _complaint(client, editor_headers, source_video_id=world["waiting"].id).status_code == 403
    )
    assert client.get("/api/v1/complaints", headers=viewer_headers).status_code == 200


def test_complaint_evidence_upload(client: TestClient, world, rights_headers) -> None:
    cid = _complaint(client, rights_headers, source_video_id=world["waiting"].id).json()["id"]
    r = client.post(
        f"/api/v1/complaints/{cid}/evidence",
        headers=rights_headers,
        files={"file": ("notice.pdf", b"%PDF-1.4 notice", "application/pdf")},
    )
    assert r.status_code == 200 and r.json()["evidence_sha256"]


def test_evaluate_endpoint_records_manual_check(client: TestClient, world, viewer_headers) -> None:
    r = client.post(
        "/api/v1/rights/evaluate",
        headers=viewer_headers,
        json={
            "source_video_id": world["waiting"].id,
            "platform": "youtube",
            "territory": "WORLDWIDE",
        },
    )
    assert r.status_code == 200 and r.json()["status"] == "VERIFIED"
    assert r.json()["context"] == "manual"
    listing = client.get(
        f"/api/v1/rights/checks?source_video_id={world['waiting'].id}", headers=viewer_headers
    ).json()
    assert listing["total"] == 1
