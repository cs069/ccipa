"""Platform takedown actions (make private / delete) for complaints, revocation and expiry.

Platform clients register themselves here (Phase 7: YouTube and Facebook). If no client is
available for a platform, the action is recorded as NOT_CONFIGURED and flagged loudly in the
audit log: the video is still live and a person must remove it by hand.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PublishingJob, TakedownAction, User
from app.models.enums import (
    Platform,
    PrivacyStatus,
    PublishingJobStatus,
    TakedownActionStatus,
    TakedownActionType,
)
from app.services import audit

log = logging.getLogger(__name__)

LIVE_JOB_STATUSES = (PublishingJobStatus.PUBLISHED, PublishingJobStatus.PROCESSING)
QUEUED_JOB_STATUSES = (
    PublishingJobStatus.PENDING,
    PublishingJobStatus.SCHEDULED,
    PublishingJobStatus.RIGHTS_CHECK,
    PublishingJobStatus.RETRY_WAIT,
)
MAX_TAKEDOWN_ATTEMPTS = 10


class TakedownClient(Protocol):
    def make_private(self, db: Session, job: PublishingJob) -> None: ...
    def delete(self, db: Session, job: PublishingJob) -> None: ...


class TakedownNotConfigured(Exception):
    pass


_clients: dict[Platform, TakedownClient] = {}
_factory: dict[Platform, object] = {}


def register_client(platform: Platform, client: TakedownClient | None) -> None:
    if client is None:
        _clients.pop(platform, None)
    else:
        _clients[platform] = client


def get_client(platform: Platform) -> TakedownClient | None:
    if platform in _clients:
        return _clients[platform]
    # Lazy default: the publishing package provides real clients when configured.
    try:
        from app.publishing.registry import takedown_client_for
    except ImportError:
        return None
    return takedown_client_for(platform)


def block_queued_jobs(db: Session, content_id: int, reason: str) -> list[int]:
    jobs = db.scalars(
        select(PublishingJob).where(
            PublishingJob.content_id == content_id, PublishingJob.status.in_(QUEUED_JOB_STATUSES)
        )
    ).all()
    for job in jobs:
        job.status = PublishingJobStatus.BLOCKED
        job.last_error = reason[:2000]
        job.last_error_code = "rights_blocked"
    return [j.id for j in jobs]


def request_takedown(
    db: Session,
    job: PublishingJob,
    action: TakedownActionType,
    reason: str,
    *,
    complaint_id: int | None = None,
    licence_id: int | None = None,
    actor: User | None = None,
) -> TakedownAction:
    existing = db.scalar(
        select(TakedownAction).where(
            TakedownAction.publishing_job_id == job.id,
            TakedownAction.action == action,
            TakedownAction.status.in_([TakedownActionStatus.PENDING, TakedownActionStatus.DONE]),
        )
    )
    if existing is not None:
        return existing
    entry = TakedownAction(
        publishing_job_id=job.id,
        action=action,
        reason=reason[:4000],
        complaint_id=complaint_id,
        licence_id=licence_id,
        requested_by_id=actor.id if actor else None,
        status=TakedownActionStatus.PENDING,
        attempts=0,
    )
    db.add(entry)
    db.flush()
    execute(db, entry, actor=actor)
    return entry


def execute(db: Session, entry: TakedownAction, actor: User | None = None) -> None:
    job = db.get(PublishingJob, entry.publishing_job_id)
    if job is None:
        entry.status = TakedownActionStatus.FAILED
        entry.error = "publishing job no longer exists"
        return
    client = get_client(job.target.platform)
    entry.attempts += 1
    if client is None:
        entry.status = TakedownActionStatus.NOT_CONFIGURED
        entry.error = (
            f"No {job.target.platform.value} client configured: remove "
            f"{job.publication_url or job.external_video_id} manually"
        )
        audit.record(
            db,
            "takedown.manual_action_required",
            actor=actor,
            entity_type="publishing_job",
            entity_id=job.id,
            details={
                "action": entry.action.value,
                "url": job.publication_url,
                "reason": entry.reason,
            },
        )
        return
    try:
        if entry.action == TakedownActionType.DELETE:
            client.delete(db, job)
        else:
            client.make_private(db, job)
    except Exception as exc:  # recorded and retried by the hourly task
        entry.status = (
            TakedownActionStatus.FAILED
            if entry.attempts >= MAX_TAKEDOWN_ATTEMPTS
            else TakedownActionStatus.PENDING
        )
        entry.error = f"{type(exc).__name__}: {exc}"[:2000]
        audit.record(
            db,
            "takedown.failed",
            actor=actor,
            entity_type="publishing_job",
            entity_id=job.id,
            details={
                "action": entry.action.value,
                "error": entry.error,
                "attempts": entry.attempts,
            },
        )
        return
    entry.status = TakedownActionStatus.DONE
    entry.error = None
    entry.executed_at = datetime.now(UTC)
    job.status = PublishingJobStatus.TAKEN_DOWN
    job.privacy_status = PrivacyStatus.PRIVATE
    audit.record(
        db,
        f"takedown.{entry.action.value}",
        actor=actor,
        entity_type="publishing_job",
        entity_id=job.id,
        details={"reason": entry.reason, "url": job.publication_url},
    )


def retry_pending(db: Session) -> int:
    pending = db.scalars(
        select(TakedownAction).where(
            TakedownAction.status.in_(
                [TakedownActionStatus.PENDING, TakedownActionStatus.NOT_CONFIGURED]
            )
        )
    ).all()
    for entry in pending:
        execute(db, entry)
    db.commit()
    return len(pending)


def live_jobs(db: Session, content_id: int) -> list[PublishingJob]:
    return list(
        db.scalars(
            select(PublishingJob).where(
                PublishingJob.content_id == content_id, PublishingJob.status.in_(LIVE_JOB_STATUSES)
            )
        )
    )
