"""Collect daily metrics for published videos from the official analytics APIs.

* YouTube: YouTube Analytics API v2 (per-video daily report) with Data API statistics fallback.
* Facebook: Graph API video insights.
* Sandbox: deterministic synthetic numbers, so dashboards can be tried locally. Sandbox rows
  are flagged `sandbox: true` in raw_payload.

NOT yet verified against the live APIs.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Analytics, PlatformAccount, PublishingJob
from app.models.enums import Platform, PublishingJobStatus
from app.publishing.base import PublishError
from app.publishing.facebook import graph
from app.publishing.jobs import SANDBOX_PREFIX
from app.publishing.youtube import YouTubeClient

log = logging.getLogger(__name__)

YT_ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
YT_METRICS = (
    "views,likes,comments,shares,estimatedMinutesWatched,averageViewDuration,subscribersGained"
)
FB_METRICS = (
    "total_video_views,total_video_impressions_unique,"
    "total_video_stories_by_action_type,total_video_avg_time_watched,"
    "total_video_view_total_time"
)


@dataclass
class Metrics:
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    reach: int | None = None
    engagement: int | None = None
    subscribers_gained: int | None = None
    followers_gained: int | None = None
    watch_time_minutes: float | None = None
    average_view_duration_seconds: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class AnalyticsSource:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    # ------------------------------------------------------------------ YouTube
    def youtube(
        self, db: Session, account: PlatformAccount, job: PublishingJob, day: date
    ) -> Metrics:
        yt = YouTubeClient(self.transport)
        resp = yt._authed(
            db,
            account,
            "GET",
            YT_ANALYTICS,
            params={
                "ids": "channel==MINE",
                "startDate": day.isoformat(),
                "endDate": day.isoformat(),
                "metrics": YT_METRICS,
                "dimensions": "day",
                "filters": f"video=={job.external_video_id}",
            },
        )
        if resp.status_code != 200:
            from app.publishing.base import classify_http

            raise classify_http(resp, "YouTube Analytics")
        data = resp.json()
        headers = [h["name"] for h in data.get("columnHeaders", [])]
        rows = data.get("rows") or []
        values = dict(zip(headers, rows[0], strict=False)) if rows else {}
        return Metrics(
            views=int(values.get("views", 0)),
            likes=int(values.get("likes", 0)),
            comments=int(values.get("comments", 0)),
            shares=int(values.get("shares", 0)),
            subscribers_gained=int(values.get("subscribersGained", 0)),
            watch_time_minutes=float(values.get("estimatedMinutesWatched", 0)),
            average_view_duration_seconds=float(values.get("averageViewDuration", 0)),
            raw=data,
        )

    # ------------------------------------------------------------------ Facebook
    def facebook(
        self, db: Session, account: PlatformAccount, job: PublishingJob, day: date
    ) -> Metrics:
        since = datetime(day.year, day.month, day.day, tzinfo=UTC)
        try:
            with httpx.Client(
                transport=self.transport, timeout=60, trust_env=self.transport is None
            ) as c:
                resp = c.get(
                    graph(f"{job.external_video_id}/video_insights"),
                    params={
                        "metric": FB_METRICS,
                        "period": "day",
                        "since": int(since.timestamp()),
                        "until": int((since + timedelta(days=1)).timestamp()),
                        "access_token": account.access_token,
                    },
                )
        except httpx.HTTPError as exc:
            raise PublishError(f"Network error: {exc}", transient=True) from exc
        if resp.status_code != 200:
            from app.publishing.base import classify_http

            raise classify_http(resp, "Facebook insights")
        data = resp.json()
        by_name: dict[str, Any] = {}
        for item in data.get("data", []):
            vals = item.get("values") or [{}]
            by_name[item.get("name", "")] = vals[-1].get("value")
        actions = by_name.get("total_video_stories_by_action_type") or {}
        likes = int(actions.get("like", 0)) if isinstance(actions, dict) else 0
        comments = int(actions.get("comment", 0)) if isinstance(actions, dict) else 0
        shares = int(actions.get("share", 0)) if isinstance(actions, dict) else 0
        total_ms = float(by_name.get("total_video_view_total_time") or 0)
        return Metrics(
            views=int(by_name.get("total_video_views") or 0),
            likes=likes,
            comments=comments,
            shares=shares,
            reach=int(by_name.get("total_video_impressions_unique") or 0),
            engagement=likes + comments + shares,
            watch_time_minutes=total_ms / 60000,
            average_view_duration_seconds=float(by_name.get("total_video_avg_time_watched") or 0)
            / 1000,
            raw=data,
        )

    # ------------------------------------------------------------------ sandbox
    @staticmethod
    def sandbox(job: PublishingJob, day: date) -> Metrics:
        seed = int(hashlib.sha256(f"{job.id}:{day}".encode()).hexdigest()[:8], 16)
        views = 50 + seed % 950
        likes = views // (8 + seed % 5)
        comments = views // (40 + seed % 9)
        shares = views // (60 + seed % 7)
        return Metrics(
            views=views,
            likes=likes,
            comments=comments,
            shares=shares,
            reach=views * 2 if job.target.platform == Platform.FACEBOOK else None,
            engagement=likes + comments + shares,
            subscribers_gained=seed % 7 if job.target.platform == Platform.YOUTUBE else None,
            followers_gained=seed % 5 if job.target.platform == Platform.FACEBOOK else None,
            watch_time_minutes=round(views * (0.4 + (seed % 50) / 100), 1),
            average_view_duration_seconds=float(20 + seed % 100),
            raw={"sandbox": True},
        )


@dataclass
class CollectReport:
    day: str
    collected: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)


def collect(
    db: Session, day: date | None = None, source: AnalyticsSource | None = None
) -> dict[str, Any]:
    sandbox_mode = get_settings().publishing_mode == "sandbox"
    # Platforms report complete days; sandbox numbers are synthetic so "today" works too.
    day = day or (datetime.now(UTC) - timedelta(days=0 if sandbox_mode else 1)).date()
    source = source or AnalyticsSource()
    report = CollectReport(day=day.isoformat())
    live = db.scalars(
        select(PublishingJob).where(
            PublishingJob.status.in_(
                [PublishingJobStatus.PUBLISHED, PublishingJobStatus.PROCESSING]
            ),
            PublishingJob.external_video_id.is_not(None),
        )
    ).all()
    for job in live:
        if job.published_at and job.published_at.date() > day:
            continue
        account = db.get(PlatformAccount, job.platform_account_id)
        if account is None:
            continue
        try:
            if account.external_account_id.startswith(SANDBOX_PREFIX):
                if not sandbox_mode:
                    continue
                m = source.sandbox(job, day)
            elif job.target.platform == Platform.YOUTUBE:
                m = source.youtube(db, account, job, day)
            else:
                m = source.facebook(db, account, job, day)
        except PublishError as exc:
            report.errors.append({"job_id": job.id, "error": str(exc)[:300]})
            continue
        row = db.scalars(
            select(Analytics).where(
                Analytics.publishing_job_id == job.id, Analytics.metric_date == day
            )
        ).first()
        if row is None:
            row = Analytics(publishing_job_id=job.id, platform=job.target.platform, metric_date=day)
            db.add(row)
        for name in (
            "views",
            "likes",
            "comments",
            "shares",
            "reach",
            "engagement",
            "subscribers_gained",
            "followers_gained",
            "watch_time_minutes",
            "average_view_duration_seconds",
        ):
            setattr(row, name, getattr(m, name))
        row.raw_payload = m.raw
        row.collected_at = datetime.now(UTC)
        report.collected += 1
    db.commit()
    return report.__dict__
