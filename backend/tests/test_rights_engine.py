from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import CopyrightComplaint, MediaAsset, RightsCheck
from app.models.enums import (
    MediaAssetType,
    Platform,
    RightsCheckContext,
    RightsStatus,
)
from app.rights.engine import ENGINE_VERSION, WORLDWIDE, RightsUse, evaluate
from tests.pipeline_helpers import add_licence, make_content, make_creator_source, make_video

PUBLISH_YT = RightsUse(platform=Platform.YOUTUBE, territory=WORLDWIDE)
PUBLISH_FB = RightsUse(platform=Platform.FACEBOOK, territory=WORLDWIDE)


@pytest.fixture
def setup(db: Session):
    creator, source = make_creator_source(db)
    video = make_video(db, source)
    return creator, source, video


def _eval(db, video, use=PUBLISH_YT, **kw):
    return evaluate(db, video, use, context=RightsCheckContext.PRE_PUBLISH, **kw)


def test_fully_licensed_use_is_verified_and_recorded(db: Session, setup) -> None:
    creator, _, video = setup
    lic = add_licence(db, creator)
    d = _eval(db, video)
    assert d.allowed and d.status == RightsStatus.VERIFIED and d.licence.id == lic.id
    db.commit()
    check = db.scalar(select(RightsCheck))
    assert check.engine_version == ENGINE_VERSION and check.platform == Platform.YOUTUBE
    assert check.territory == WORLDWIDE and all(r["passed"] for r in check.results.values())


def test_no_licence_is_blocked(db: Session, setup) -> None:
    _, _, video = setup
    d = _eval(db, video)
    assert d.status == RightsStatus.BLOCKED and "licence_exists" in d.reasons[0]


@pytest.mark.parametrize(
    "overrides, expected_status, failing",
    [
        ({"status": RightsStatus.PENDING}, RightsStatus.BLOCKED, "licence_status_verified"),
        (
            {"status": RightsStatus.REVOKED, "revoked_at": datetime.now(UTC)},
            RightsStatus.REVOKED,
            "licence_status_verified",
        ),
        ({"status": RightsStatus.EXPIRED}, RightsStatus.EXPIRED, "licence_status_verified"),
        (
            {
                "valid_from": datetime.now(UTC) - timedelta(days=30),
                "expires_at": datetime.now(UTC) - timedelta(days=1),
            },
            RightsStatus.EXPIRED,
            "within_validity_window",
        ),
        (
            {
                "valid_from": datetime.now(UTC) + timedelta(days=5),
                "expires_at": datetime.now(UTC) + timedelta(days=50),
            },
            RightsStatus.EXPIRED,
            "within_validity_window",
        ),
        ({"allow_translation": False}, RightsStatus.BLOCKED, "translation"),
        ({"allow_editing": False}, RightsStatus.BLOCKED, "editing"),
        ({"allow_derivative_works": False}, RightsStatus.BLOCKED, "derivative_works"),
        ({"allow_commercial_use": False}, RightsStatus.BLOCKED, "commercial_use"),
        ({"allow_youtube": False}, RightsStatus.BLOCKED, "platform_youtube"),
        ({"territories_allowed": ["IN"]}, RightsStatus.BLOCKED, "territory"),
        ({"territories_excluded": ["US"]}, RightsStatus.BLOCKED, "territory"),
        ({"evidence_sha256": None}, RightsStatus.BLOCKED, "evidence_present"),
        ({"attribution_text": ""}, RightsStatus.BLOCKED, "attribution"),
    ],
)
def test_each_missing_permission_blocks(
    db: Session, setup, overrides, expected_status, failing
) -> None:
    creator, _, video = setup
    add_licence(db, creator, **overrides)
    d = _eval(db, video)
    assert d.status == expected_status
    assert not d.results[failing]["passed"]


def test_platform_specific_permission(db: Session, setup) -> None:
    creator, _, video = setup
    add_licence(db, creator, allow_facebook=False)
    assert _eval(db, video, PUBLISH_YT).allowed
    assert not _eval(db, video, PUBLISH_FB).allowed


def test_territory_limited_licence_ok_for_discovery_not_for_public_upload(
    db: Session, setup
) -> None:
    creator, _, video = setup
    add_licence(db, creator, territories_allowed=["IN", "US"])
    assert evaluate(db, video, RightsUse(), context=RightsCheckContext.DISCOVERY).allowed
    assert evaluate(db, video, RightsUse(territory="IN"), context=RightsCheckContext.MANUAL).allowed
    assert not _eval(db, video).allowed  # a public upload is visible worldwide


def test_commercial_not_required_when_channels_not_monetised(
    db: Session, setup, monkeypatch
) -> None:
    creator, _, video = setup
    add_licence(db, creator, allow_commercial_use=False)
    assert not _eval(db, video).allowed
    monkeypatch.setattr(get_settings(), "channels_monetised", False)
    assert _eval(db, video).allowed


def test_most_specific_licence_wins(db: Session, setup) -> None:
    creator, source, video = setup
    add_licence(db, creator, allow_youtube=False, reference="creator-wide")
    video_lic = add_licence(db, creator, source_video_id=video.id, reference="video-only")
    d = _eval(db, video)
    assert d.allowed and d.licence.id == video_lic.id


def test_inactive_creator_blocks(db: Session, setup) -> None:
    creator, _, video = setup
    add_licence(db, creator)
    creator.is_active = False
    db.commit()
    assert not _eval(db, video).results["creator_permission"]["passed"]


def test_reusing_source_clips_needs_music_and_footage_clearance(db: Session, setup) -> None:
    creator, _, video = setup
    add_licence(db, creator)
    use = RightsUse(platform=Platform.YOUTUBE, territory=WORLDWIDE, uses_source_clips=True)
    d = _eval(db, video, use)
    assert not d.results["source_music_cleared"]["passed"]
    assert not d.results["source_footage_cleared"]["passed"]


def test_third_party_assets_need_their_own_licence(db: Session, setup) -> None:
    creator, _, video = setup
    add_licence(db, creator)
    content = make_content(db, video)
    music = MediaAsset(
        content_id=content.id,
        asset_type=MediaAssetType.MUSIC,
        storage_key="m/1.mp3",
        mime_type="audio/mpeg",
        size_bytes=1,
        sha256="1" * 64,
    )
    db.add(music)
    db.commit()
    d = _eval(db, video, content=content)
    assert not d.allowed and not d.results[f"asset_{music.id}_music"]["passed"]
    music_lic = add_licence(db, creator, reference="music", music_cleared=True)
    music.licence_id = music_lic.id
    db.commit()
    assert _eval(db, video, content=content).allowed


def test_open_complaint_blocks(db: Session, setup) -> None:
    creator, _, video = setup
    add_licence(db, creator)
    db.add(
        CopyrightComplaint(
            source_video_id=video.id,
            complainant_name="X",
            received_via="email",
            claim_details="This is my video",
            received_at=datetime.now(UTC),
        )
    )
    db.commit()
    d = _eval(db, video)
    assert not d.allowed and not d.results["no_open_complaint"]["passed"]
