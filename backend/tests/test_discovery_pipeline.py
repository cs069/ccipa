from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.provider import set_analysis_provider
from app.discovery.analysis import analyse_pending
from app.discovery.eligibility import precheck_all
from app.discovery.scanner import scan_all, scan_source
from app.discovery.selection import day_window, select_daily
from app.models import AuditLog, RightsCheck, Source, SourceVideo
from app.models.enums import RightsStatus, SourceType, SourceVideoStatus
from tests.discovery_helpers import (
    FakeAnalysis,
    add_licence,
    fetcher_for,
    make_creator_source,
    rss,
)

FEED = [
    {"id": "BV1", "title": "为什么天空是蓝色的", "duration": "05:12"},
    {"id": "BV2", "title": "黑洞里面有什么", "duration": "10:00"},
    {"id": "BV3", "title": "明星八卦合集", "duration": "03:00"},
]


@pytest.fixture
def fake_ai():
    fake = FakeAnalysis()
    set_analysis_provider(fake)
    yield fake
    set_analysis_provider(None)


def _serve(body: bytes, etag: str | None = None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if etag and request.headers.get("if-none-match") == etag:
            return httpx.Response(304)
        return httpx.Response(200, content=body, headers={"etag": etag} if etag else {})

    return fetcher_for(handler), calls


def _statuses(db: Session) -> dict[str, str]:
    db.expire_all()
    return {v.external_id: v.status.value for v in db.scalars(select(SourceVideo))}


# --- scanning ---------------------------------------------------------------------------


def test_rss_discovery_stores_new_videos(db: Session) -> None:
    _, source = make_creator_source(db)
    fetcher, _ = _serve(rss(FEED))
    report = scan_source(db, source, fetcher)
    assert report.status == "ok" and report.new == 3 and report.duplicates == 0
    videos = db.scalars(select(SourceVideo).order_by(SourceVideo.external_id)).all()
    assert [v.external_id for v in videos] == ["BV1", "BV2", "BV3"]
    assert videos[0].title_original == "为什么天空是蓝色的" and videos[0].duration_seconds == 312
    assert videos[0].raw_metadata["registered"] == "rss"
    assert source.last_scan_status == "ok" and source.last_scanned_at is not None


def test_rescan_skips_known_videos_and_uses_conditional_get(db: Session) -> None:
    _, source = make_creator_source(db)
    fetcher, calls = _serve(rss(FEED), etag='"abc"')
    scan_source(db, source, fetcher)
    assert source.http_etag == '"abc"'
    second = scan_source(db, source, fetcher)
    assert second.status == "not_modified"
    assert calls[-1].headers["if-none-match"] == '"abc"'
    # Feed changed (no etag) -> parsed again, but nothing is stored twice.
    fetcher2, _ = _serve(rss([*FEED, {"id": "BV4", "title": "长城是怎样建成的"}]))
    third = scan_source(db, source, fetcher2)
    assert third.new == 1 and third.already_known == 3
    assert db.scalar(select(func.count()).select_from(SourceVideo)) == 4


def test_duplicate_detection_across_sources(db: Session) -> None:
    creator, source = make_creator_source(db)
    mirror = Source(
        creator_id=creator.id,
        name="Mirror",
        source_type=SourceType.RSS,
        url="https://mirror.example.cn/feed.xml",
        config={"max_items": 50},
    )
    db.add(mirror)
    db.commit()
    scan_source(db, source, _serve(rss(FEED))[0])
    report = scan_source(
        db,
        mirror,
        _serve(
            rss([{"id": "X9", "title": "【转载】为什么天空是蓝色的 (高清)", "duration": "05:13"}])
        )[0],
    )
    assert report.duplicates == 1 and report.new == 0
    dup = db.scalar(select(SourceVideo).where(SourceVideo.external_id == "X9"))
    original = db.scalar(select(SourceVideo).where(SourceVideo.external_id == "BV1"))
    assert dup.status == SourceVideoStatus.DUPLICATE and dup.duplicate_of_id == original.id


def test_duplicate_within_one_feed_stored_once(db: Session) -> None:
    _, source = make_creator_source(db)
    report = scan_source(db, source, _serve(rss([FEED[0], FEED[0]]))[0])
    assert report.new == 1 and report.already_known == 1


def test_failed_scan_recorded_and_isolated(db: Session) -> None:
    creator, good = make_creator_source(db)
    bad = Source(
        creator_id=creator.id,
        name="Broken",
        source_type=SourceType.RSS,
        url="https://broken.example.cn/feed.xml",
        config={},
    )
    db.add(bad)
    db.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "broken.example.cn":
            return httpx.Response(503)
        return httpx.Response(200, content=rss(FEED))

    reports = scan_all(db, fetcher_for(handler))
    by_id = {r.source_id: r for r in reports}
    assert by_id[good.id].new == 3
    assert by_id[bad.id].status == "error" and "503" in by_id[bad.id].error
    db.refresh(bad)
    assert bad.consecutive_failures == 1 and bad.last_scan_status == "error"
    assert db.scalar(select(AuditLog).where(AuditLog.action == "source.scan_failed"))


def test_access_denied_is_not_bypassed(db: Session) -> None:
    _, source = make_creator_source(db)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(403)

    report = scan_source(db, source, fetcher_for(handler))
    assert report.status == "error" and len(calls) == 1  # one request, no retries/workarounds


def test_inactive_and_manual_sources_not_scanned(db: Session) -> None:
    creator, source = make_creator_source(db)
    source.is_active = False
    db.add(
        Source(
            creator_id=creator.id,
            name="Manual",
            source_type=SourceType.MANUAL,
            url="https://space.example.cn/lab",
            config={},
        )
    )
    db.commit()
    fetcher, calls = _serve(rss(FEED))
    assert scan_all(db, fetcher) == [] and calls == []


def test_creator_api_source_uses_env_credentials(db: Session, monkeypatch) -> None:
    monkeypatch.setenv("CCIPA_SOURCE_LAB", "s3cret")
    _, source = make_creator_source(
        db,
        url="https://api.example.cn/v1/videos",
        source_type=SourceType.CREATOR_API,
        config={
            "format": "json",
            "auth": "bearer",
            "credentials_env_var": "CCIPA_SOURCE_LAB",
            "items_path": "items",
            "field_map": {},
            "language": "zh",
            "max_items": 50,
        },
    )
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "J1",
                        "title": "黑洞里面有什么",
                        "url": "https://api.example.cn/v/J1",
                        "duration": 600,
                    }
                ]
            },
        )

    report = scan_source(db, source, fetcher_for(handler))
    assert report.new == 1 and seen["auth"] == "Bearer s3cret"
    # The secret never lands in the database or the audit log.
    for log in db.scalars(select(AuditLog)):
        assert "s3cret" not in str(log.details)


def test_missing_credentials_env_var_fails_cleanly(db: Session, monkeypatch) -> None:
    monkeypatch.delenv("CCIPA_SOURCE_MISSING", raising=False)
    _, source = make_creator_source(
        db,
        url="https://api.example.cn/v1/videos",
        source_type=SourceType.CREATOR_API,
        config={
            "format": "json",
            "auth": "bearer",
            "credentials_env_var": "CCIPA_SOURCE_MISSING",
            "field_map": {},
            "max_items": 50,
        },
    )
    report = scan_source(db, source, _serve(b"{}")[0])
    assert report.status == "error" and "CCIPA_SOURCE_MISSING" in report.error


# --- analysis -----------------------------------------------------------------------------


def test_chinese_title_translation_and_filters(db: Session, fake_ai) -> None:
    _, source = make_creator_source(db)
    feed = [
        *FEED,
        {"id": "BV5", "title": "震惊！科学家都看呆了"},
        {"id": "BV6", "title": "政策解读"},
        {"id": "BV7", "title": "一个冷知识"},
    ]
    scan_source(db, source, _serve(rss(feed))[0])
    report = analyse_pending(db)
    assert report.analysed == 2 and report.rejected == 4
    sky = db.scalar(select(SourceVideo).where(SourceVideo.external_id == "BV1"))
    assert sky.title_en == "Why is the sky blue?" and sky.category.value == "everyday_phenomena"
    assert sky.status == SourceVideoStatus.ANALYSED and 0 < sky.selection_score <= 1
    reasons = {v.external_id: v.status_reason for v in db.scalars(select(SourceVideo))}
    assert "category" in reasons["BV3"]
    assert "sensational" in reasons["BV5"]
    assert "political" in reasons["BV6"]
    assert "educational score" in reasons["BV7"]
    assert reasons["BV1"] is None


def test_low_reliability_source_rejected(db: Session, fake_ai) -> None:
    _, source = make_creator_source(db, reliability=0.2)
    scan_source(db, source, _serve(rss(FEED[:1]))[0])
    analyse_pending(db)
    v = db.scalar(select(SourceVideo))
    assert v.status == SourceVideoStatus.REJECTED and "reliability" in v.status_reason


def test_stale_video_rejected(db: Session, fake_ai) -> None:
    _, source = make_creator_source(db)
    scan_source(
        db, source, _serve(rss([{**FEED[0], "date": "Mon, 01 Jan 2024 00:00:00 +0800"}]))[0]
    )
    analyse_pending(db)
    assert "days ago" in db.scalar(select(SourceVideo)).status_reason


def test_duplicates_are_not_analysed(db: Session, fake_ai) -> None:
    _, source = make_creator_source(db)
    scan_source(db, source, _serve(rss([FEED[0], {**FEED[0], "id": "copy"}]))[0])
    analyse_pending(db)
    assert fake_ai.calls == ["为什么天空是蓝色的"]


def test_ai_not_configured_leaves_videos_waiting(db: Session) -> None:
    set_analysis_provider(None)
    _, source = make_creator_source(db)
    scan_source(db, source, _serve(rss(FEED))[0])
    report = analyse_pending(db)
    assert report.pending == 3 and "not configured" in report.note
    assert set(_statuses(db).values()) == {"discovered"}


def test_ai_failure_retried_next_run(db: Session, fake_ai) -> None:
    _, source = make_creator_source(db)
    scan_source(db, source, _serve(rss(FEED[:1]))[0])
    fake_ai.fail_on = {"天空"}
    assert analyse_pending(db).failed == 1
    assert _statuses(db) == {"BV1": "discovered"}
    fake_ai.fail_on = set()
    assert analyse_pending(db).analysed == 1


# --- rights pre-check ---------------------------------------------------------------------


def _analysed(db: Session, fake_ai, feed=FEED):
    creator, source = make_creator_source(db)
    scan_source(db, source, _serve(rss(feed))[0])
    analyse_pending(db)
    return creator, source


def test_no_licence_blocks(db: Session, fake_ai) -> None:
    _analysed(db, fake_ai)
    report = precheck_all(db)
    assert report.eligible == 0 and report.blocked == 2
    v = db.scalar(select(SourceVideo).where(SourceVideo.external_id == "BV1"))
    assert v.status == SourceVideoStatus.RIGHTS_BLOCKED and "no licence" in v.status_reason
    check = db.scalar(select(RightsCheck).where(RightsCheck.source_video_id == v.id))
    assert check.status == RightsStatus.BLOCKED and check.engine_version


def test_verified_creator_licence_makes_eligible(db: Session, fake_ai) -> None:
    creator, _ = _analysed(db, fake_ai)
    add_licence(db, creator)
    report = precheck_all(db)
    assert report.eligible == 2
    checks = db.scalars(select(RightsCheck)).all()
    assert all(c.status == RightsStatus.VERIFIED for c in checks)
    assert all(c.results["derivative_works"]["passed"] for c in checks)


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"status": RightsStatus.PENDING, "verified_at": None}, "licence_status_verified"),
        (
            {
                "expires_at": datetime.now(UTC) - timedelta(days=1),
                "valid_from": datetime.now(UTC) - timedelta(days=30),
            },
            "within_validity_window",
        ),
        ({"allow_translation": False}, "translation"),
        ({"allow_derivative_works": False}, "derivative_works"),
        ({"allow_youtube": False, "allow_facebook": False}, "any_platform"),
        ({"territories_allowed": []}, "territory"),
        ({"attribution_text": None}, "attribution"),
    ],
)
def test_incomplete_licence_blocks(db: Session, fake_ai, overrides, reason) -> None:
    creator, _ = _analysed(db, fake_ai)
    add_licence(db, creator, **overrides)
    assert precheck_all(db).eligible == 0
    v = db.scalar(select(SourceVideo).where(SourceVideo.external_id == "BV1"))
    assert reason in v.status_reason


def test_licence_for_other_source_does_not_apply(db: Session, fake_ai) -> None:
    creator, _ = _analysed(db, fake_ai)
    other = Source(
        creator_id=creator.id,
        name="Other",
        source_type=SourceType.RSS,
        url="https://other.example.cn/feed.xml",
        config={},
    )
    db.add(other)
    db.commit()
    add_licence(db, creator, source_id=other.id)
    assert precheck_all(db).eligible == 0


def test_blocked_video_rechecked_after_licence_verified(db: Session, fake_ai) -> None:
    creator, _ = _analysed(db, fake_ai)
    assert precheck_all(db).eligible == 0
    add_licence(db, creator)
    report = precheck_all(db)
    assert report.eligible == 2 and len(report.newly_eligible) == 2


def test_revoked_licence_removes_eligibility(db: Session, fake_ai) -> None:
    creator, _ = _analysed(db, fake_ai)
    lic = add_licence(db, creator)
    precheck_all(db)
    lic.status = RightsStatus.REVOKED
    lic.revoked_at = datetime.now(UTC)
    db.commit()
    assert precheck_all(db).eligible == 0
    assert "rights_blocked" in set(_statuses(db).values())


# --- daily selection ----------------------------------------------------------------------


def _many_eligible(db: Session, fake_ai, n: int):
    feed = [
        {"id": f"V{i}", "title": f"科学问题第{i}集", "duration": f"0{i % 9 + 1}:00"}
        for i in range(n)
    ]
    creator, _ = _analysed(db, fake_ai, feed)
    add_licence(db, creator)
    precheck_all(db)


def test_daily_limit_of_five(db: Session, fake_ai) -> None:
    _many_eligible(db, fake_ai, 8)
    first = select_daily(db)
    assert len(first.selected_ids) == 5 and first.eligible_remaining == 3
    second = select_daily(db)  # same day: quota already used
    assert second.selected_ids == [] and second.already_selected == 5
    assert list(_statuses(db).values()).count("selected") == 5


def test_next_day_gets_a_fresh_quota(db: Session, fake_ai) -> None:
    _many_eligible(db, fake_ai, 8)
    select_daily(db)
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    assert len(select_daily(db, now=tomorrow).selected_ids) == 3


def test_fewer_eligible_means_fewer_selected(db: Session, fake_ai) -> None:
    creator, _ = _analysed(db, fake_ai)  # 2 eligible-worthy, 1 rejected
    add_licence(db, creator)
    precheck_all(db)
    report = select_daily(db)
    assert len(report.selected_ids) == 2
    statuses = _statuses(db)
    assert statuses["BV3"] == "rejected"  # never used to fill the quota


def test_nothing_selected_without_rights(db: Session, fake_ai) -> None:
    _analysed(db, fake_ai)
    precheck_all(db)
    assert select_daily(db).selected_ids == []


def test_selection_prefers_higher_scores(db: Session, fake_ai) -> None:
    creator, _ = _analysed(db, fake_ai)
    add_licence(db, creator)
    precheck_all(db)
    from app.core.config import get_settings

    settings = get_settings()
    original = settings.daily_source_selection_limit
    settings.daily_source_selection_limit = 1
    try:
        chosen = select_daily(db).selected_ids
    finally:
        settings.daily_source_selection_limit = original
    best = db.scalar(select(SourceVideo).where(SourceVideo.external_id == "BV1"))
    assert chosen == [best.id]  # sky (0.9) beats black hole (0.85)


def test_day_window_uses_kolkata_time() -> None:
    # 20:00 UTC on 29 Nov is 01:30 IST on 30 Nov.
    start, end, day = day_window(datetime(2026, 11, 29, 20, 0, tzinfo=UTC))
    assert day == "2026-11-30"
    assert start == datetime(2026, 11, 29, 18, 30, tzinfo=UTC)
    assert end - start == timedelta(days=1)
