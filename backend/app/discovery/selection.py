"""08:00 stage, part 2: select at most DAILY_SOURCE_SELECTION_LIMIT eligible videos per day.

The day is the calendar day in the configured timezone (Asia/Kolkata). Only ELIGIBLE videos
are ever selected; if fewer qualify, fewer are selected. The limit is a ceiling, not a target.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import SourceVideo
from app.models.enums import SourceVideoStatus
from app.services import audit


@dataclass
class SelectionReport:
    day: str
    limit: int
    already_selected: int
    selected_ids: list[int] = field(default_factory=list)
    eligible_remaining: int = 0


def day_window(now: datetime) -> tuple[datetime, datetime, str]:
    tz = ZoneInfo(get_settings().timezone)
    local = now.astimezone(tz)
    start = datetime.combine(local.date(), time.min, tzinfo=tz)
    return (
        start.astimezone(UTC),
        (start + timedelta(days=1)).astimezone(UTC),
        local.date().isoformat(),
    )


def selected_today(db: Session, now: datetime) -> int:
    start, end, _ = day_window(now)
    return (
        db.scalar(
            select(func.count())
            .select_from(SourceVideo)
            .where(SourceVideo.selected_for_date >= start, SourceVideo.selected_for_date < end)
        )
        or 0
    )


def select_daily(db: Session, now: datetime | None = None) -> SelectionReport:
    now = now or datetime.now(UTC)
    limit = get_settings().daily_source_selection_limit
    _, _, day = day_window(now)
    already = selected_today(db, now)
    report = SelectionReport(day=day, limit=limit, already_selected=already)
    remaining = max(0, limit - already)
    candidates = db.scalars(
        select(SourceVideo)
        .where(SourceVideo.status == SourceVideoStatus.ELIGIBLE)
        .order_by(
            SourceVideo.selection_score.desc().nulls_last(),
            SourceVideo.published_at.desc().nulls_last(),
            SourceVideo.id,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for video in candidates[:remaining]:
        video.status = SourceVideoStatus.SELECTED
        video.selected_for_date = now
        report.selected_ids.append(video.id)
    report.eligible_remaining = max(0, len(candidates) - len(report.selected_ids))
    audit.record(db, "discovery.selected", details=report.__dict__)
    db.commit()
    return report
