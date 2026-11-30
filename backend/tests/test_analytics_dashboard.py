from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import select

from app.analytics import collector, reports
from app.core.config import get_settings
from app.models import Analytics, PlatformAccount
from app.models.enums import Platform, PublishingJobStatus, PublishTarget
from tests.discovery_helpers import make_creator_source
from tests.pipeline_helpers import make_account, make_content, make_job, make_video


def _published(db, platform=Platform.YOUTUBE, target=PublishTarget.YOUTUBE_LONG):
    _, source = make_creator_source(db)
    video = make_video(db, source)
    content = make_content(db, video)
    acct = make_account(db, platform)
    job = make_job(db, content, acct, target=target)
    job.published_at = datetime.now(UTC) - timedelta(days=3)
    db.commit()
    return job, acct


def test_collect_youtube_analytics(db):
    job, _ = _published(db)
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        return httpx.Response(
            200,
            json={
                "columnHeaders": [
                    {"name": n}
                    for n in [
                        "day",
                        "views",
                        "likes",
                        "comments",
                        "shares",
                        "estimatedMinutesWatched",
                        "averageViewDuration",
                        "subscribersGained",
                    ]
                ],
                "rows": [["2026-11-28", 120, 10, 2, 3, 55.5, 40, 4]],
            },
        )

    acct = db.get(PlatformAccount, job.platform_account_id)
    acct.token_expires_at = datetime.now(UTC) + timedelta(hours=1)
    db.commit()
    day = (datetime.now(UTC) - timedelta(days=1)).date()
    out = collector.collect(db, day, collector.AnalyticsSource(httpx.MockTransport(handler)))
    assert out["collected"] == 1 and not out["errors"]
    row = db.scalars(select(Analytics)).one()
    assert (row.views, row.likes, row.subscribers_gained) == (120, 10, 4)
    assert f"video%3D%3D{job.external_video_id}" in seen["url"] or "video==" in seen["url"]
    # idempotent per day
    collector.collect(db, day, collector.AnalyticsSource(httpx.MockTransport(handler)))
    assert len(db.scalars(select(Analytics)).all()) == 1


def test_collect_facebook_insights(db):
    job, _ = _published(db, Platform.FACEBOOK, PublishTarget.FACEBOOK_VIDEO)

    def handler(req):
        assert "video_insights" in str(req.url)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"name": "total_video_views", "values": [{"value": 300}]},
                    {"name": "total_video_impressions_unique", "values": [{"value": 900}]},
                    {
                        "name": "total_video_stories_by_action_type",
                        "values": [{"value": {"like": 20, "comment": 5, "share": 7}}],
                    },
                    {"name": "total_video_avg_time_watched", "values": [{"value": 15000}]},
                    {"name": "total_video_view_total_time", "values": [{"value": 600000}]},
                ]
            },
        )

    day = (datetime.now(UTC) - timedelta(days=1)).date()
    collector.collect(db, day, collector.AnalyticsSource(httpx.MockTransport(handler)))
    row = db.scalars(select(Analytics)).one()
    assert (row.views, row.reach, row.likes, row.shares) == (300, 900, 20, 7)
    assert row.watch_time_minutes == 10 and row.average_view_duration_seconds == 15


def test_collect_errors_are_reported_not_raised(db):
    _published(db)

    def handler(req):
        if "oauth2" in str(req.url):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return httpx.Response(500, json={"error": {"message": "boom"}})

    out = collector.collect(
        db, date.today(), collector.AnalyticsSource(httpx.MockTransport(handler))
    )
    assert out["collected"] == 0 and out["errors"]


def test_sandbox_metrics_only_in_sandbox_mode(db, monkeypatch):
    job, acct = _published(db)
    acct.external_account_id = "sandbox-youtube"
    db.commit()
    day = (datetime.now(UTC) - timedelta(days=1)).date()
    assert collector.collect(db, day)["collected"] == 0
    monkeypatch.setattr(get_settings(), "publishing_mode", "sandbox")
    assert collector.collect(db, day)["collected"] == 1
    assert db.scalars(select(Analytics)).one().raw_payload == {"sandbox": True}


def test_reports_and_csv(db):
    job, _ = _published(db)
    d1 = date(2026, 11, 1)
    for i, views in enumerate([10, 20, 30]):
        db.add(
            Analytics(
                publishing_job_id=job.id,
                platform=Platform.YOUTUBE,
                metric_date=d1 + timedelta(days=i),
                views=views,
                likes=1,
                comments=0,
                shares=0,
            )
        )
    job.title = "=HYPERLINK(evil)"
    db.commit()
    s = reports.summary(db, d1, d1 + timedelta(days=4))
    assert s["totals"]["views"] == 60 and len(s["series"]) == 5
    assert s["series"][1]["youtube_views"] == 20
    assert s["top_videos"][0]["views"] == 60
    m = reports.monthly(db, 2026, 11)
    assert m["totals"]["views"] == 60 and len(m["series"]) == 30
    csv_text = reports.to_csv(s)
    assert "'=HYPERLINK" in csv_text


def test_dashboard_api(client, db, viewer_headers, admin_headers):
    job, _ = _published(db)
    job.status = PublishingJobStatus.SCHEDULED
    job.scheduled_at = datetime.now(UTC) + timedelta(hours=2)
    job.external_video_id = None
    db.commit()
    r = client.get("/api/v1/dashboard/overview", headers=viewer_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["upcoming_jobs"][0]["id"] == job.id
    assert body["settings"]["allow_public_publishing"] is False
    r = client.get("/api/v1/analytics/summary?format=csv", headers=viewer_headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert (
        client.get("/api/v1/analytics/monthly?month=2026-13", headers=viewer_headers).status_code
        == 422
    )
    assert client.get("/api/v1/analytics/daily", headers=viewer_headers).status_code == 200
    assert client.get("/api/v1/audit-logs", headers=viewer_headers).status_code == 403
    r = client.get("/api/v1/audit-logs?action=auth.", headers=admin_headers)
    assert r.status_code == 200 and r.json()["total"] >= 1
    assert (
        client.post("/api/v1/analytics/collect", json={}, headers=admin_headers).status_code == 200
    )


def test_dashboard_is_served_with_strict_csp(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/app/"
    r = client.get("/app/")
    assert r.status_code == 200 and '<div id="root">' in r.text
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    assert r.headers["cache-control"] == "no-cache"
    api = client.get("/api/v1/dashboard/overview")
    assert api.headers["content-security-policy"].startswith("default-src 'none'")


def test_manual_registration_accepts_licensed_media_url(client, db, editor_headers):
    _, source = make_creator_source(db)
    r = client.post(
        "/api/v1/source-videos",
        headers=editor_headers,
        json={
            "source_id": source.id,
            "external_id": "M1",
            "url": "https://example.cn/v/M1",
            "title_original": "标题",
            "media_url": "https://cdn.example.cn/M1.mp4",
        },
    )
    assert r.status_code == 201, r.text
    from app.models import SourceVideo
    from app.production.media import media_url

    assert media_url(db.get(SourceVideo, r.json()["id"])) == "https://cdn.example.cn/M1.mp4"
    bad = client.post(
        "/api/v1/source-videos",
        headers=editor_headers,
        json={
            "source_id": source.id,
            "external_id": "M2",
            "url": "https://example.cn/v/M2",
            "title_original": "标题",
            "media_url": "file:///etc/passwd",
        },
    )
    assert bad.status_code == 422
