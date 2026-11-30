"""Licence lifecycle consequences: expiry and revocation ripple through the pipeline.

When a licence stops being usable, every video it covered is re-evaluated by the rights
engine (another licence may still cover it). Where nothing covers it any more:
* not-yet-produced videos go to RIGHTS_BLOCKED;
* content in production is BLOCKED and queued publishing jobs are BLOCKED;
* live uploads are made private on the platform (reversible) and flagged for review.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Content, Licence, Source, SourceVideo, User
from app.models.enums import (
    ContentStatus,
    RightsCheckContext,
    RightsStatus,
    SourceVideoStatus,
    TakedownActionType,
)
from app.rights import takedown
from app.rights.engine import WORLDWIDE, RightsUse, evaluate
from app.services import audit

PRE_PRODUCTION = (SourceVideoStatus.ELIGIBLE, SourceVideoStatus.SELECTED)
INACTIVE_CONTENT = (ContentStatus.TAKEN_DOWN, ContentStatus.BLOCKED)


def covered_videos(db: Session, lic: Licence) -> list[SourceVideo]:
    if lic.source_video_id is not None:
        stmt = select(SourceVideo).where(SourceVideo.id == lic.source_video_id)
    elif lic.source_id is not None:
        stmt = select(SourceVideo).where(SourceVideo.source_id == lic.source_id)
    else:
        stmt = select(SourceVideo).join(Source).where(Source.creator_id == lic.creator_id)
    stmt = stmt.where(
        SourceVideo.status.notin_([SourceVideoStatus.DUPLICATE, SourceVideoStatus.REJECTED])
    )
    return list(db.scalars(stmt))


def reassess(db: Session, lic: Licence, cause: str, actor: User | None = None) -> dict:
    now = datetime.now(UTC)
    summary = {
        "videos_blocked": 0,
        "content_blocked": 0,
        "jobs_blocked": 0,
        "takedowns_requested": 0,
    }
    for video in covered_videos(db, lic):
        decision = evaluate(
            db, video, RightsUse(), context=RightsCheckContext.PERIODIC, actor=actor, now=now
        )
        content = db.scalar(select(Content).where(Content.source_video_id == video.id))
        if decision.allowed:
            continue
        reason = f"licence {lic.id} {cause}: " + "; ".join(decision.reasons)
        if video.status in PRE_PRODUCTION or video.status == SourceVideoStatus.ANALYSED:
            video.status = SourceVideoStatus.RIGHTS_BLOCKED
            video.status_reason = reason[:2000]
            summary["videos_blocked"] += 1
        if content is None:
            continue
        summary["jobs_blocked"] += len(takedown.block_queued_jobs(db, content.id, reason))
        if content.status not in INACTIVE_CONTENT and content.status != ContentStatus.PUBLISHED:
            content.status = ContentStatus.BLOCKED
            content.status_reason = reason[:2000]
            summary["content_blocked"] += 1
        for job in takedown.live_jobs(db, content.id):
            platform_decision = evaluate(
                db,
                video,
                RightsUse(platform=job.target.platform, territory=WORLDWIDE),
                context=RightsCheckContext.PERIODIC,
                content=content,
                publishing_job_id=job.id,
                now=now,
            )
            if not platform_decision.allowed:
                takedown.request_takedown(
                    db, job, TakedownActionType.MAKE_PRIVATE, reason, licence_id=lic.id, actor=actor
                )
                summary["takedowns_requested"] += 1
    audit.record(
        db,
        f"licence.{cause}_reassessed",
        actor=actor,
        entity_type="licence",
        entity_id=lic.id,
        details=summary,
    )
    return summary


def expire_licences(db: Session, now: datetime | None = None) -> list[int]:
    now = now or datetime.now(UTC)
    due = db.scalars(
        select(Licence).where(
            Licence.status.in_([RightsStatus.VERIFIED, RightsStatus.PENDING]),
            Licence.expires_at.is_not(None),
            Licence.expires_at <= now,
        )
    ).all()
    for lic in due:
        lic.status = RightsStatus.EXPIRED
        audit.record(
            db,
            "licence.expired",
            entity_type="licence",
            entity_id=lic.id,
            details={"expires_at": lic.expires_at.isoformat()},
        )
        reassess(db, lic, "expired")
    db.commit()
    return [lic.id for lic in due]
