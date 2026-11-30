"""Builders for content / publishing objects used by Phase 4+ tests."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.models import Content, MediaAsset, PlatformAccount, PublishingJob, SourceVideo
from app.models.enums import (
    ContentCategory,
    ContentStatus,
    MediaAssetType,
    Platform,
    PublishingJobStatus,
    PublishTarget,
    SourceVideoStatus,
    VideoFormat,
)
from tests.discovery_helpers import add_licence, make_creator_source


def make_video(
    db: Session,
    source,
    external_id: str = "BV1",
    status: SourceVideoStatus = SourceVideoStatus.ELIGIBLE,
) -> SourceVideo:
    v = SourceVideo(
        source_id=source.id,
        external_id=external_id,
        url=f"https://www.example.cn/v/{external_id}",
        title_original="为什么天空是蓝色的",
        title_en="Why is the sky blue?",
        category=ContentCategory.EVERYDAY_PHENOMENA,
        status=status,
        educational_score=0.9,
        reliability_score=0.8,
        selection_score=0.8,
    )
    db.add(v)
    db.commit()
    return v


def make_content(
    db: Session, video: SourceVideo, status: ContentStatus = ContentStatus.READY
) -> Content:
    c = Content(
        source_video_id=video.id,
        title="Why is the sky blue?",
        category=ContentCategory.EVERYDAY_PHENOMENA,
        status=status,
    )
    db.add(c)
    db.commit()
    return c


def make_account(db: Session, platform: Platform = Platform.YOUTUBE) -> PlatformAccount:
    acct = PlatformAccount(
        platform=platform,
        external_account_id=f"acct-{platform.value}",
        display_name=f"Test {platform.value}",
        access_token="tok",
        refresh_token="refresh",
    )
    db.add(acct)
    db.commit()
    return acct


def make_job(
    db: Session,
    content: Content,
    account: PlatformAccount,
    target: PublishTarget = PublishTarget.YOUTUBE_SHORT,
    status: PublishingJobStatus = PublishingJobStatus.PUBLISHED,
) -> PublishingJob:
    asset = MediaAsset(
        content_id=content.id,
        asset_type=MediaAssetType.RENDERED_VIDEO,
        format=target.video_format,
        storage_key=f"c/{uuid.uuid4().hex}.mp4",
        mime_type="video/mp4",
        size_bytes=10,
        sha256="0" * 64,
    )
    db.add(asset)
    db.flush()
    job = PublishingJob(
        content_id=content.id,
        platform_account_id=account.id,
        target=target,
        video_asset_id=asset.id,
        title=content.title,
        idempotency_key=uuid.uuid4().hex,
        status=status,
    )
    if status == PublishingJobStatus.PUBLISHED:
        job.external_video_id = f"ext-{uuid.uuid4().hex[:8]}"
        job.publication_url = f"https://example.com/watch/{job.external_video_id}"
    db.add(job)
    db.commit()
    return job


class FakeTakedownClient:
    def __init__(self, fail_times: int = 0) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail_times = fail_times

    def make_private(self, db, job) -> None:
        self._do("make_private", job)

    def delete(self, db, job) -> None:
        self._do("delete", job)

    def _do(self, action, job) -> None:
        self.calls.append((action, job.id))
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("platform temporarily unavailable")


__all__ = ["add_licence", "make_creator_source", "VideoFormat"]
