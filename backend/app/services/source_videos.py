from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ConflictError, NotFoundError
from app.discovery.fingerprint import content_fingerprint, durations_match
from app.models import Source, SourceVideo
from app.models.enums import SourceVideoStatus
from app.services import sources


def get(db: Session, video_id: int) -> SourceVideo:
    video = db.get(SourceVideo, video_id)
    if video is None:
        raise NotFoundError("Source video not found")
    return video


def find_fingerprint_duplicate(
    db: Session,
    fingerprint: str | None,
    duration_seconds: int | None,
    exclude_id: int | None = None,
) -> SourceVideo | None:
    """Earliest non-duplicate video with the same title fingerprint and a matching duration."""
    if fingerprint is None:
        return None
    stmt = (
        select(SourceVideo)
        .where(
            SourceVideo.content_fingerprint == fingerprint,
            SourceVideo.status != SourceVideoStatus.DUPLICATE,
        )
        .order_by(SourceVideo.id)
    )
    if exclude_id is not None:
        stmt = stmt.where(SourceVideo.id != exclude_id)
    for candidate in db.scalars(stmt):
        if durations_match(candidate.duration_seconds, duration_seconds):
            return candidate
    return None


def exists(db: Session, source_id: int, external_id: str) -> bool:
    return (
        db.scalar(
            select(SourceVideo.id).where(
                SourceVideo.source_id == source_id, SourceVideo.external_id == external_id
            )
        )
        is not None
    )


def ingest(db: Session, source: Source, data: dict[str, Any], origin: str) -> SourceVideo:
    """Store a newly seen video, flagging it DUPLICATE if it matches an earlier one.

    Callers must check `exists()` first; the unique constraint is the last line of defence.
    """
    fingerprint = content_fingerprint(data["title_original"])
    data = {**data, "category": data.get("category") or source.default_category}
    media_url = data.pop("media_url", None)
    raw = {"registered": origin, **data.pop("raw_metadata", {})}
    if media_url:
        raw["media_url"] = media_url
    video = SourceVideo(
        **data,
        source_id=source.id,
        content_fingerprint=fingerprint,
        status=SourceVideoStatus.DISCOVERED,
        raw_metadata=raw,
    )
    original = find_fingerprint_duplicate(db, fingerprint, data.get("duration_seconds"))
    if original is not None:
        video.status = SourceVideoStatus.DUPLICATE
        video.duplicate_of_id = original.id
        video.status_reason = f"Same title and duration as source video {original.id}"
    db.add(video)
    db.flush()
    return video


def register_manual(db: Session, data: dict[str, Any]) -> SourceVideo:
    source = sources.get(db, data["source_id"])
    if not source.is_active:
        raise AppError("Cannot register videos on an inactive source", code="source_inactive")
    if exists(db, source.id, data["external_id"]):
        raise ConflictError("This video is already registered for this source")
    fields = {k: v for k, v in data.items() if k != "source_id"}
    return ingest(db, source, fields, origin="manual")


def list_stmt(source_id: int | None, status: SourceVideoStatus | None):  # type: ignore[no-untyped-def]
    stmt = select(SourceVideo).order_by(SourceVideo.discovered_at.desc(), SourceVideo.id.desc())
    if source_id is not None:
        stmt = stmt.where(SourceVideo.source_id == source_id)
    if status is not None:
        stmt = stmt.where(SourceVideo.status == status)
    return stmt
