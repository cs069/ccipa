"""Aggregated reports for the dashboard: overview, daily and monthly analytics."""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.discovery.selection import day_window
from app.models import (
    Analytics,
    Content,
    CopyrightComplaint,
    Licence,
    PublishingJob,
    SourceVideo,
    TakedownAction,
)
from app.models.enums import (
    ComplaintStatus,
    ContentStatus,
    PublishingJobStatus,
    RightsStatus,
    SourceVideoStatus,
    TakedownActionStatus,
)

METRICS = (
    "views",
    "likes",
    "comments",
    "shares",
    "reach",
    "engagement",
    "subscribers_gained",
    "followers_gained",
    "watch_time_minutes",
)


def _counts(db: Session, column) -> dict[str, int]:  # type: ignore[no-untyped-def]
    return {
        str(getattr(k, "value", k)): v
        for k, v in db.execute(select(column, func.count()).group_by(column)).all()
    }


def overview(db: Session) -> dict[str, Any]:
    now = datetime.now(UTC)
    start, end, day = day_window(now)
    s = get_settings()
    soon = now + timedelta(days=30)
    upcoming = db.scalars(
        select(PublishingJob)
        .where(
            PublishingJob.status.in_(
                [PublishingJobStatus.SCHEDULED, PublishingJobStatus.RETRY_WAIT]
            ),
            PublishingJob.scheduled_at <= soon,
        )
        .order_by(PublishingJob.scheduled_at)
        .limit(10)
    ).all()
    expiring = db.scalar(
        select(func.count())
        .select_from(Licence)
        .where(
            Licence.status == RightsStatus.VERIFIED,
            Licence.expires_at.is_not(None),
            Licence.expires_at <= now + timedelta(days=30),
        )
    )
    return {
        "day": day,
        "timezone": s.timezone,
        "daily_limit": s.daily_source_selection_limit,
        "selected_today": db.scalar(
            select(func.count())
            .select_from(SourceVideo)
            .where(SourceVideo.selected_for_date >= start, SourceVideo.selected_for_date < end)
        ),
        "source_videos": _counts(db, SourceVideo.status),
        "content": _counts(db, Content.status),
        "publishing_jobs": _counts(db, PublishingJob.status),
        "licences": _counts(db, Licence.status),
        "awaiting_review": db.scalar(
            select(func.count())
            .select_from(Content)
            .where(Content.status == ContentStatus.AWAITING_REVIEW)
        ),
        "open_complaints": db.scalar(
            select(func.count())
            .select_from(CopyrightComplaint)
            .where(
                CopyrightComplaint.status.in_([ComplaintStatus.OPEN, ComplaintStatus.UNDER_REVIEW])
            )
        ),
        "manual_takedowns": db.scalar(
            select(func.count())
            .select_from(TakedownAction)
            .where(TakedownAction.status == TakedownActionStatus.NOT_CONFIGURED)
        ),
        "licences_expiring_30d": expiring,
        "rights_blocked_videos": db.scalar(
            select(func.count())
            .select_from(SourceVideo)
            .where(SourceVideo.status == SourceVideoStatus.RIGHTS_BLOCKED)
        ),
        "upcoming_jobs": [
            {
                "id": j.id,
                "target": j.target.value,
                "title": j.title,
                "privacy": j.privacy_status.value,
                "scheduled_at": j.scheduled_at.isoformat() if j.scheduled_at else None,
                "status": j.status.value,
            }
            for j in upcoming
        ],
        "settings": {
            "allow_public_publishing": s.allow_public_publishing,
            "publishing_mode": s.publishing_mode,
            "ai_provider": s.ai_provider,
            "require_script_review": s.require_script_review,
            "channels_monetised": s.channels_monetised,
        },
    }


def _sum_row(rows: list[Analytics]) -> dict[str, float]:
    out: dict[str, float] = {m: 0 for m in METRICS}
    for r in rows:
        for m in METRICS:
            out[m] += getattr(r, m) or 0
    out["watch_time_minutes"] = round(out["watch_time_minutes"], 1)
    return out


def summary(db: Session, start: date, end: date) -> dict[str, Any]:
    """Totals, per-platform totals, a daily series and top videos for [start, end]."""
    rows = db.scalars(
        select(Analytics).where(Analytics.metric_date >= start, Analytics.metric_date <= end)
    ).all()
    jobs = (
        {
            j.id: j
            for j in db.scalars(
                select(PublishingJob).where(
                    PublishingJob.id.in_({r.publishing_job_id for r in rows})
                )
            ).all()
        }
        if rows
        else {}
    )
    by_platform: dict[str, list[Analytics]] = {}
    by_day: dict[str, list[Analytics]] = {}
    by_job: dict[int, list[Analytics]] = {}
    for r in rows:
        by_platform.setdefault(r.platform.value, []).append(r)
        by_day.setdefault(r.metric_date.isoformat(), []).append(r)
        by_job.setdefault(r.publishing_job_id, []).append(r)
    series = []
    d = start
    while d <= end:
        day_rows = by_day.get(d.isoformat(), [])
        yt = [r for r in day_rows if r.platform.value == "youtube"]
        fb = [r for r in day_rows if r.platform.value == "facebook"]
        series.append(
            {
                "date": d.isoformat(),
                "youtube_views": sum(r.views for r in yt),
                "facebook_views": sum(r.views for r in fb),
                "engagement": sum(r.likes + r.comments + r.shares for r in day_rows),
            }
        )
        d += timedelta(days=1)
    top = sorted(by_job.items(), key=lambda kv: -sum(r.views for r in kv[1]))[:10]
    published = db.scalar(
        select(func.count())
        .select_from(PublishingJob)
        .where(
            PublishingJob.published_at >= datetime(start.year, start.month, start.day, tzinfo=UTC),
            PublishingJob.published_at
            < datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1),
        )
    )
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "totals": _sum_row(list(rows)),
        "platforms": {p: _sum_row(rs) for p, rs in by_platform.items()},
        "series": series,
        "published_in_period": published,
        "top_videos": [
            {
                "job_id": jid,
                "title": jobs[jid].title if jid in jobs else "?",
                "target": jobs[jid].target.value if jid in jobs else None,
                "url": jobs[jid].publication_url if jid in jobs else None,
                **_sum_row(rs),
            }
            for jid, rs in top
        ],
    }


def daily(db: Session, day: date) -> dict[str, Any]:
    return {"type": "daily", **summary(db, day, day)}


def monthly(db: Session, year: int, month: int) -> dict[str, Any]:
    last = calendar.monthrange(year, month)[1]
    return {
        "type": "monthly",
        "month": f"{year:04d}-{month:02d}",
        **summary(db, date(year, month, 1), date(year, month, last)),
    }


def to_csv(report: dict[str, Any]) -> str:
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "youtube_views", "facebook_views", "engagement"])
    for row in report["series"]:
        w.writerow([row["date"], row["youtube_views"], row["facebook_views"], row["engagement"]])
    w.writerow([])
    w.writerow(["top_video_title", "target", "views", "likes", "comments", "shares", "url"])
    for v in report["top_videos"]:
        # Neutralise spreadsheet formula injection in titles.
        title = str(v["title"])
        if title[:1] in ("=", "+", "-", "@"):
            title = "'" + title
        w.writerow(
            [title, v["target"], v["views"], v["likes"], v["comments"], v["shares"], v["url"]]
        )
    return buf.getvalue()
