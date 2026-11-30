"""Copyright complaint intake and the takedown workflow.

Receiving a complaint immediately stops further publishing of the affected content (the rights
engine treats an open complaint as a failed check). An emergency complaint additionally makes
every live upload private at once. Upholding a complaint keeps the content down and can
permanently delete the uploads; rejecting or withdrawing it lets the pipeline re-evaluate.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, NotFoundError
from app.core.files import validate_evidence
from app.models import Content, CopyrightComplaint, SourceVideo, User
from app.models.enums import (
    ComplaintStatus,
    ContentStatus,
    SourceVideoStatus,
    TakedownActionType,
)
from app.rights import takedown
from app.services import audit
from app.services.storage import get_storage, sha256_hex

ACTIVE = (ComplaintStatus.OPEN, ComplaintStatus.UNDER_REVIEW)


class ComplaintStateError(AppError):
    status_code = 409
    code = "invalid_complaint_state"


def get(db: Session, complaint_id: int) -> CopyrightComplaint:
    c = db.get(CopyrightComplaint, complaint_id)
    if c is None:
        raise NotFoundError("Complaint not found")
    return c


def _content_for(db: Session, c: CopyrightComplaint) -> Content | None:
    if c.content_id is not None:
        return db.get(Content, c.content_id)
    if c.source_video_id is not None:
        return db.scalar(select(Content).where(Content.source_video_id == c.source_video_id))
    return None


def _freeze(db: Session, c: CopyrightComplaint, actor: User | None) -> dict[str, Any]:
    """Stop all further use of the affected video/content."""
    reason = f"copyright complaint {c.id}"
    out: dict[str, Any] = {"jobs_blocked": [], "takedowns": []}
    video = db.get(SourceVideo, c.source_video_id) if c.source_video_id else None
    content = _content_for(db, c)
    if video is None and content is not None:
        video = db.get(SourceVideo, content.source_video_id)
        c.source_video_id = video.id if video else None
    if video is not None and video.status in (
        SourceVideoStatus.ANALYSED,
        SourceVideoStatus.ELIGIBLE,
        SourceVideoStatus.SELECTED,
    ):
        video.status = SourceVideoStatus.RIGHTS_BLOCKED
        video.status_reason = reason
    if content is not None:
        c.content_id = content.id
        out["jobs_blocked"] = takedown.block_queued_jobs(db, content.id, reason)
        if content.status not in (ContentStatus.TAKEN_DOWN, ContentStatus.PUBLISHED):
            content.status = ContentStatus.BLOCKED
            content.status_reason = reason
        if c.emergency:
            for job in takedown.live_jobs(db, content.id):
                action = takedown.request_takedown(
                    db, job, TakedownActionType.MAKE_PRIVATE, reason, complaint_id=c.id, actor=actor
                )
                out["takedowns"].append({"job": job.id, "status": action.status.value})
    return out


def create(db: Session, data: dict[str, Any], actor: User) -> CopyrightComplaint:
    if data.get("source_video_id") and db.get(SourceVideo, data["source_video_id"]) is None:
        raise NotFoundError("Source video not found")
    if data.get("content_id") and db.get(Content, data["content_id"]) is None:
        raise NotFoundError("Content not found")
    if not data.get("source_video_id") and not data.get("content_id"):
        raise AppError(
            "A complaint must name a source video or content",
            code="validation_error",
            status_code=422,
        )
    fields = {**data, "received_at": data.get("received_at") or datetime.now(UTC)}
    c = CopyrightComplaint(**fields, status=ComplaintStatus.OPEN, created_by_id=actor.id)
    db.add(c)
    db.flush()
    effects = _freeze(db, c, actor)
    audit.record(
        db,
        "complaint.received",
        actor=actor,
        entity_type="complaint",
        entity_id=c.id,
        details={"emergency": c.emergency, "complainant": c.complainant_name, **effects},
    )
    return c


def attach_evidence(c: CopyrightComplaint, data: bytes) -> None:
    kind = validate_evidence(data, get_settings().max_evidence_upload_bytes)
    digest = sha256_hex(data)
    key = f"complaints/{c.id}/evidence/{digest}.{kind.extension}"
    get_storage().put(key, data, kind.mime_type)
    c.evidence_storage_key, c.evidence_sha256 = key, digest


def emergency_takedown(db: Session, c: CopyrightComplaint, actor: User) -> dict[str, Any]:
    if c.status not in ACTIVE and c.status != ComplaintStatus.UPHELD:
        raise ComplaintStateError(f"Complaint is {c.status.value}")
    c.emergency = True
    effects = _freeze(db, c, actor)
    audit.record(
        db,
        "complaint.emergency_takedown",
        actor=actor,
        entity_type="complaint",
        entity_id=c.id,
        details=effects,
    )
    return effects


def start_review(c: CopyrightComplaint, actor: User) -> None:
    if c.status != ComplaintStatus.OPEN:
        raise ComplaintStateError("Only OPEN complaints can move to review")
    c.status = ComplaintStatus.UNDER_REVIEW
    c.handled_by_id = actor.id


def uphold(
    db: Session, c: CopyrightComplaint, actor: User, notes: str, delete_uploads: bool
) -> dict[str, Any]:
    if c.status not in ACTIVE:
        raise ComplaintStateError(f"Complaint is already {c.status.value}")
    c.status = ComplaintStatus.UPHELD
    c.resolved_at = datetime.now(UTC)
    c.resolution_notes = notes
    c.handled_by_id = actor.id
    c.emergency = True  # upheld => everything live must come down
    effects = _freeze(db, c, actor)
    content = _content_for(db, c)
    if content is not None:
        content.status = ContentStatus.TAKEN_DOWN
        content.taken_down_at = datetime.now(UTC)
        content.takedown_reason = f"copyright complaint {c.id} upheld: {notes}"[:2000]
        if delete_uploads:
            from app.models import PublishingJob
            from app.models.enums import PublishingJobStatus

            jobs = db.scalars(
                select(PublishingJob).where(
                    PublishingJob.content_id == content.id,
                    PublishingJob.external_video_id.is_not(None),
                    PublishingJob.status.in_(
                        [*takedown.LIVE_JOB_STATUSES, PublishingJobStatus.TAKEN_DOWN]
                    ),
                )
            ).all()
            effects["deleted"] = [
                {
                    "job": j.id,
                    "status": takedown.request_takedown(
                        db,
                        j,
                        TakedownActionType.DELETE,
                        f"complaint {c.id} upheld",
                        complaint_id=c.id,
                        actor=actor,
                    ).status.value,
                }
                for j in jobs
            ]
    audit.record(
        db,
        "complaint.upheld",
        actor=actor,
        entity_type="complaint",
        entity_id=c.id,
        details={"notes": notes, "delete_uploads": delete_uploads, **effects},
    )
    return effects


def dismiss(
    db: Session, c: CopyrightComplaint, actor: User, notes: str, status: ComplaintStatus
) -> None:
    """Reject or withdraw. Publishing does not resume automatically: the video re-enters the
    pipeline and must pass the rights engine again; blocked content needs a person to restore."""
    if c.status not in ACTIVE:
        raise ComplaintStateError(f"Complaint is already {c.status.value}")
    c.status = status
    c.resolved_at = datetime.now(UTC)
    c.resolution_notes = notes
    c.handled_by_id = actor.id
    video = db.get(SourceVideo, c.source_video_id) if c.source_video_id else None
    if (
        video is not None
        and video.status == SourceVideoStatus.RIGHTS_BLOCKED
        and (video.status_reason or "").startswith("copyright complaint")
    ):
        video.status = SourceVideoStatus.ANALYSED
        video.status_reason = f"complaint {c.id} {status.value}; awaiting rights re-check"
    audit.record(
        db,
        f"complaint.{status.value}",
        actor=actor,
        entity_type="complaint",
        entity_id=c.id,
        details={"notes": notes},
    )


def list_stmt(status: ComplaintStatus | None):  # type: ignore[no-untyped-def]
    stmt = select(CopyrightComplaint).order_by(CopyrightComplaint.received_at.desc())
    if status is not None:
        stmt = stmt.where(CopyrightComplaint.status == status)
    return stmt
