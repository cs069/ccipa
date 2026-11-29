from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Content,
    Creator,
    Licence,
    MediaAsset,
    PlatformAccount,
    PublishingJob,
    Source,
    SourceVideo,
)
from app.models.enums import (
    ContentCategory,
    MediaAssetType,
    Platform,
    PrivacyStatus,
    PublishTarget,
    RightsStatus,
    SourceType,
    VideoFormat,
)


def _creator_source(db: Session) -> tuple[Creator, Source]:
    creator = Creator(
        name="Science Lab", name_zh="科学实验室", home_platform="bilibili", platform_handle="123"
    )
    db.add(creator)
    db.flush()
    source = Source(
        creator_id=creator.id,
        name="Lab RSS",
        source_type=SourceType.RSS,
        url="https://example.cn/feed.xml",
    )
    db.add(source)
    db.flush()
    return creator, source


def _video(db: Session, source: Source, external_id: str = "v1") -> SourceVideo:
    v = SourceVideo(
        source_id=source.id,
        external_id=external_id,
        url=f"https://example.cn/{external_id}",
        title_original="为什么天空是蓝色的",
    )
    db.add(v)
    db.flush()
    return v


def test_source_video_unique_per_source(db: Session) -> None:
    _, source = _creator_source(db)
    _video(db, source, "dup")
    db.add(SourceVideo(source_id=source.id, external_id="dup", url="https://x", title_original="x"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_licence_permissions_default_to_denied(db: Session) -> None:
    creator, _ = _creator_source(db)
    lic = Licence(
        creator_id=creator.id,
        reference="AGR-1",
        licence_type="written_agreement",
        valid_from=datetime.now(UTC),
    )
    db.add(lic)
    db.flush()
    db.refresh(lic)
    assert lic.status == RightsStatus.PENDING
    for flag in (
        "allow_commercial_use",
        "allow_translation",
        "allow_editing",
        "allow_derivative_works",
        "allow_youtube",
        "allow_facebook",
        "music_cleared",
        "third_party_footage_cleared",
    ):
        assert getattr(lic, flag) is False, flag
    assert lic.territories_allowed == []


def test_licence_expiry_must_follow_start(db: Session) -> None:
    creator, _ = _creator_source(db)
    now = datetime.now(UTC)
    db.add(
        Licence(
            creator_id=creator.id,
            reference="AGR-2",
            licence_type="x",
            valid_from=now,
            expires_at=now - timedelta(days=1),
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_revoked_licence_requires_timestamp(db: Session) -> None:
    creator, _ = _creator_source(db)
    db.add(
        Licence(
            creator_id=creator.id,
            reference="AGR-3",
            licence_type="x",
            valid_from=datetime.now(UTC),
            status=RightsStatus.REVOKED,
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_invalid_enum_value_rejected_by_database(db: Session) -> None:
    creator, _ = _creator_source(db)
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO licences (creator_id, reference, licence_type, status, valid_from, "
                "allow_commercial_use, allow_translation, allow_editing, allow_derivative_works, "
                "allow_youtube, allow_facebook, territories_allowed, territories_excluded, "
                "music_cleared, third_party_footage_cleared, attribution_required) VALUES "
                "(:cid, 'r', 't', 'MAYBE', now(), false, false, false, false, false, false, "
                "'[]', '[]', false, false, true)"
            ),
            {"cid": creator.id},
        )


def test_oauth_tokens_encrypted_at_rest(db: Session) -> None:
    acct = PlatformAccount(
        platform=Platform.YOUTUBE,
        external_account_id="UC123",
        display_name="Channel",
        access_token="ya29.secret-access",
        refresh_token="1//secret-refresh",
    )
    db.add(acct)
    db.commit()
    raw = db.execute(text("SELECT access_token, refresh_token FROM platform_accounts")).one()
    assert "secret" not in raw.access_token and "secret" not in raw.refresh_token
    db.expire_all()
    assert db.get(PlatformAccount, acct.id).access_token == "ya29.secret-access"


def _publish_fixture(db: Session) -> tuple[Content, PlatformAccount, MediaAsset]:
    _, source = _creator_source(db)
    video = _video(db, source)
    content = Content(
        source_video_id=video.id,
        title="Why the sky is blue",
        category=ContentCategory.EVERYDAY_PHENOMENA,
    )
    acct = PlatformAccount(platform=Platform.YOUTUBE, external_account_id="UC1", display_name="c")
    db.add_all([content, acct])
    db.flush()
    asset = MediaAsset(
        content_id=content.id,
        asset_type=MediaAssetType.RENDERED_VIDEO,
        format=VideoFormat.SHORT,
        storage_key="c/1/short.mp4",
        mime_type="video/mp4",
        size_bytes=10,
        sha256="0" * 64,
    )
    db.add(asset)
    db.flush()
    return content, acct, asset


def test_duplicate_publishing_job_rejected(db: Session) -> None:
    content, acct, asset = _publish_fixture(db)
    kw = dict(
        content_id=content.id,
        platform_account_id=acct.id,
        target=PublishTarget.YOUTUBE_SHORT,
        video_asset_id=asset.id,
        title="t",
    )
    db.add(PublishingJob(idempotency_key="k1", **kw))
    db.flush()
    db.add(PublishingJob(idempotency_key="k2", **kw))
    with pytest.raises(IntegrityError):
        db.flush()


def test_publishing_job_defaults_private(db: Session) -> None:
    content, acct, asset = _publish_fixture(db)
    job = PublishingJob(
        content_id=content.id,
        platform_account_id=acct.id,
        target=PublishTarget.YOUTUBE_SHORT,
        video_asset_id=asset.id,
        title="t",
        idempotency_key="k",
    )
    db.add(job)
    db.flush()
    assert job.privacy_status == PrivacyStatus.PRIVATE


def test_publish_target_helpers() -> None:
    assert PublishTarget.FACEBOOK_REEL.platform == Platform.FACEBOOK
    assert PublishTarget.FACEBOOK_REEL.video_format == VideoFormat.SHORT
    assert PublishTarget.YOUTUBE_LONG.video_format == VideoFormat.LONG
