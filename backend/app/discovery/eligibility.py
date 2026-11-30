"""08:00 stage, part 1: discovery-time rights pre-check, using the rights engine.

At discovery the target platform is not decided yet, so the use checked is "at least one
platform, at least one territory". The engine runs again before production and before every
upload for the exact platform and worldwide distribution.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import SourceVideo
from app.models.enums import RightsCheckContext, SourceVideoStatus
from app.rights.engine import RightsUse, evaluate


@dataclass
class PrecheckReport:
    eligible: int = 0
    blocked: int = 0
    newly_eligible: list[int] = field(default_factory=list)


def precheck_video(db: Session, video: SourceVideo, now: datetime) -> bool:
    decision = evaluate(db, video, RightsUse(), context=RightsCheckContext.DISCOVERY, now=now)
    if decision.allowed:
        video.status = SourceVideoStatus.ELIGIBLE
        video.status_reason = None
    else:
        video.status = SourceVideoStatus.RIGHTS_BLOCKED
        video.status_reason = f"rights {decision.status.value}: " + "; ".join(decision.reasons)
    return decision.allowed


def precheck_all(db: Session) -> PrecheckReport:
    now = datetime.now(UTC)
    since = now - timedelta(days=get_settings().rights_recheck_days)
    videos = db.scalars(
        select(SourceVideo)
        .where(
            SourceVideo.status.in_(
                [
                    SourceVideoStatus.ANALYSED,
                    SourceVideoStatus.RIGHTS_BLOCKED,
                    SourceVideoStatus.ELIGIBLE,
                ]
            ),
            SourceVideo.discovered_at >= since,
        )
        .order_by(SourceVideo.id)
    ).all()
    report = PrecheckReport()
    for video in videos:
        was = video.status
        if precheck_video(db, video, now):
            report.eligible += 1
            if was != SourceVideoStatus.ELIGIBLE:
                report.newly_eligible.append(video.id)
        else:
            report.blocked += 1
    db.commit()
    return report
