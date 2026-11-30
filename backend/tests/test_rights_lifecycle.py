from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Content, PublishingJob, SourceVideo, TakedownAction
from app.models.enums import (
    ContentStatus,
    Platform,
    PublishingJobStatus,
    PublishTarget,
    RightsStatus,
    SourceVideoStatus,
    TakedownActionStatus,
    TakedownActionType,
)
from app.rights import takedown
from app.rights.lifecycle import expire_licences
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
def fake_clients():
    yt, fb = FakeTakedownClient(), FakeTakedownClient()
    takedown.register_client(Platform.YOUTUBE, yt)
    takedown.register_client(Platform.FACEBOOK, fb)
    yield yt, fb
    takedown.register_client(Platform.YOUTUBE, None)
    takedown.register_client(Platform.FACEBOOK, None)


@pytest.fixture
def world(db: Session):
    creator, source = make_creator_source(db)
    lic = add_licence(db, creator, expires_at=datetime.now(UTC) + timedelta(hours=1))
    eligible = make_video(db, source, "E1", SourceVideoStatus.ELIGIBLE)
    produced = make_video(db, source, "P1", SourceVideoStatus.PRODUCED)
    content = make_content(db, produced, ContentStatus.PUBLISHED)
    yt, fb = make_account(db, Platform.YOUTUBE), make_account(db, Platform.FACEBOOK)
    live = make_job(db, content, yt, PublishTarget.YOUTUBE_SHORT)
    queued = make_job(db, content, fb, PublishTarget.FACEBOOK_REEL, PublishingJobStatus.SCHEDULED)
    return {
        "creator": creator,
        "source": source,
        "licence": lic,
        "eligible": eligible,
        "content": content,
        "live": live,
        "queued": queued,
    }


def test_expiry_job_blocks_everything_downstream(db: Session, world, fake_clients) -> None:
    yt, _ = fake_clients
    expired = expire_licences(db, now=datetime.now(UTC) + timedelta(hours=2))
    assert expired == [world["licence"].id]
    db.expire_all()
    assert world["licence"].status == RightsStatus.EXPIRED
    assert db.get(SourceVideo, world["eligible"].id).status == SourceVideoStatus.RIGHTS_BLOCKED
    assert db.get(PublishingJob, world["queued"].id).status == PublishingJobStatus.BLOCKED
    live = db.get(PublishingJob, world["live"].id)
    assert live.status == PublishingJobStatus.TAKEN_DOWN and yt.calls == [("make_private", live.id)]
    assert db.scalar(select(AuditLog).where(AuditLog.action == "licence.expired"))


def test_expiry_does_nothing_before_due(db: Session, world, fake_clients) -> None:
    assert expire_licences(db) == []
    assert fake_clients[0].calls == []


def test_other_valid_licence_keeps_content_live(db: Session, world, fake_clients) -> None:
    add_licence(db, world["creator"], reference="renewal")
    expire_licences(db, now=datetime.now(UTC) + timedelta(hours=2))
    db.expire_all()
    assert db.get(SourceVideo, world["eligible"].id).status == SourceVideoStatus.ELIGIBLE
    assert db.get(PublishingJob, world["live"].id).status == PublishingJobStatus.PUBLISHED
    assert fake_clients[0].calls == []


def test_revoking_via_api_takes_live_uploads_private(
    client: TestClient, db: Session, world, rights_headers, fake_clients
) -> None:
    resp = client.post(
        f"/api/v1/licences/{world['licence'].id}/revoke",
        json={"reason": "Creator withdrew permission"},
        headers=rights_headers,
    )
    assert resp.status_code == 200
    db.expire_all()
    assert db.get(PublishingJob, world["live"].id).status == PublishingJobStatus.TAKEN_DOWN
    assert db.get(PublishingJob, world["queued"].id).status == PublishingJobStatus.BLOCKED


def test_without_platform_client_manual_action_is_flagged(db: Session, world) -> None:
    expire_licences(db, now=datetime.now(UTC) + timedelta(hours=2))
    action = db.scalar(select(TakedownAction))
    assert action.status == TakedownActionStatus.NOT_CONFIGURED
    assert "manually" in action.error
    # The job is NOT reported as taken down: it is still live on the platform.
    assert db.get(PublishingJob, world["live"].id).status == PublishingJobStatus.PUBLISHED
    assert db.scalar(select(AuditLog).where(AuditLog.action == "takedown.manual_action_required"))


def test_failed_takedown_is_retried(db: Session, world) -> None:
    flaky = FakeTakedownClient(fail_times=1)
    takedown.register_client(Platform.YOUTUBE, flaky)
    try:
        entry = takedown.request_takedown(
            db, world["live"], TakedownActionType.MAKE_PRIVATE, "test"
        )
        assert entry.status == TakedownActionStatus.PENDING and entry.attempts == 1
        assert takedown.retry_pending(db) == 1
        db.refresh(entry)
        assert entry.status == TakedownActionStatus.DONE and entry.attempts == 2
    finally:
        takedown.register_client(Platform.YOUTUBE, None)


def test_takedown_request_is_idempotent(db: Session, world, fake_clients) -> None:
    a = takedown.request_takedown(db, world["live"], TakedownActionType.MAKE_PRIVATE, "x")
    b = takedown.request_takedown(db, world["live"], TakedownActionType.MAKE_PRIVATE, "x")
    assert a.id == b.id and len(fake_clients[0].calls) == 1


def test_content_status_untouched_if_published(db: Session, world, fake_clients) -> None:
    expire_licences(db, now=datetime.now(UTC) + timedelta(hours=2))
    # Published content keeps its status; its jobs carry the takedown state.
    assert db.get(Content, world["content"].id).status == ContentStatus.PUBLISHED
