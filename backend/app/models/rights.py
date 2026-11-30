from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TimestampMixin
from app.models.enums import (
    ComplaintStatus,
    Platform,
    RightsCheckContext,
    RightsStatus,
    TakedownActionStatus,
    TakedownActionType,
    db_enum,
)
from app.models.types import JSONType, TZDateTime

if TYPE_CHECKING:
    from app.models.creator import Creator


class Licence(IdMixin, TimestampMixin, Base):
    """A grant of rights from a creator.

    Scope: creator-wide (source_id and source_video_id NULL), one source, or one
    video. Every permission defaults to False — anything not explicitly granted
    is treated as not granted by the rights engine.
    """

    __tablename__ = "licences"

    creator_id: Mapped[int] = mapped_column(
        ForeignKey("creators.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="RESTRICT"), index=True
    )
    source_video_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_videos.id", ondelete="RESTRICT"), index=True
    )
    reference: Mapped[str] = mapped_column(String(200), nullable=False)  # contract / agreement no.
    licence_type: Mapped[str] = mapped_column(String(64), nullable=False)  # e.g. written_agreement
    status: Mapped[RightsStatus] = mapped_column(
        db_enum(RightsStatus, "rights_status"), nullable=False, default=RightsStatus.PENDING
    )
    valid_from: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(TZDateTime())

    allow_commercial_use: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_translation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_editing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_derivative_works: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_youtube: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_facebook: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # ISO-3166 alpha-2 codes, or ["WORLDWIDE"]. Empty list = no territory granted.
    territories_allowed: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    territories_excluded: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    music_cleared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    third_party_footage_cleared: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    attribution_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    attribution_text: Mapped[str | None] = mapped_column(Text)

    # Evidence: object-storage key of the signed agreement / email, with its hash.
    evidence_storage_key: Mapped[str | None] = mapped_column(String(1024))
    evidence_sha256: Mapped[str | None] = mapped_column(String(64))
    evidence_notes: Mapped[str | None] = mapped_column(Text)

    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    verified_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    creator: Mapped[Creator] = relationship(back_populates="licences")

    __table_args__ = (
        CheckConstraint("expires_at IS NULL OR expires_at > valid_from", name="expiry_after_start"),
        CheckConstraint(
            "status <> 'REVOKED' OR revoked_at IS NOT NULL", name="revoked_has_timestamp"
        ),
        Index("ix_licences_status_expires", "status", "expires_at"),
    )


class RightsCheck(IdMixin, Base):
    """Immutable record of one rights-engine evaluation (audit evidence)."""

    __tablename__ = "rights_checks"

    source_video_id: Mapped[int] = mapped_column(
        ForeignKey("source_videos.id", ondelete="CASCADE"), nullable=False
    )
    licence_id: Mapped[int | None] = mapped_column(ForeignKey("licences.id", ondelete="SET NULL"))
    content_id: Mapped[int | None] = mapped_column(ForeignKey("content.id", ondelete="SET NULL"))
    publishing_job_id: Mapped[int | None] = mapped_column(
        ForeignKey("publishing_jobs.id", ondelete="SET NULL")
    )
    context: Mapped[RightsCheckContext] = mapped_column(
        db_enum(RightsCheckContext, "rights_check_context"), nullable=False
    )
    platform: Mapped[Platform | None] = mapped_column(db_enum(Platform, "platform"))
    territory: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[RightsStatus] = mapped_column(
        db_enum(RightsStatus, "rights_status"), nullable=False
    )
    # {"creator_permission": {"passed": true, "detail": "..."}, ...}
    results: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    reasons: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    checked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    checked_at: Mapped[datetime] = mapped_column(
        TZDateTime(), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_rights_checks_video_checked", "source_video_id", "checked_at"),
        Index("ix_rights_checks_job", "publishing_job_id"),
    )


class CopyrightComplaint(IdMixin, TimestampMixin, Base):
    """A copyright complaint or takedown request, from a rights holder or a platform."""

    __tablename__ = "copyright_complaints"

    source_video_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_videos.id", ondelete="SET NULL"), index=True
    )
    content_id: Mapped[int | None] = mapped_column(
        ForeignKey("content.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[ComplaintStatus] = mapped_column(
        db_enum(ComplaintStatus, "complaint_status"), nullable=False, default=ComplaintStatus.OPEN
    )
    emergency: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    complainant_name: Mapped[str] = mapped_column(String(200), nullable=False)
    complainant_email: Mapped[str | None] = mapped_column(String(320))
    complainant_organisation: Mapped[str | None] = mapped_column(String(200))
    received_via: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # email|platform|form|other
    platform_reference: Mapped[str | None] = mapped_column(String(200))
    claim_details: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_storage_key: Mapped[str | None] = mapped_column(String(1024))
    evidence_sha256: Mapped[str | None] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    handled_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    __table_args__ = (
        CheckConstraint("source_video_id IS NOT NULL OR content_id IS NOT NULL", name="has_target"),
        Index("ix_copyright_complaints_status", "status"),
    )


class TakedownAction(IdMixin, TimestampMixin, Base):
    """One platform-side action taken because of a complaint, licence revocation or expiry."""

    __tablename__ = "takedown_actions"

    complaint_id: Mapped[int | None] = mapped_column(
        ForeignKey("copyright_complaints.id", ondelete="SET NULL"), index=True
    )
    licence_id: Mapped[int | None] = mapped_column(ForeignKey("licences.id", ondelete="SET NULL"))
    publishing_job_id: Mapped[int] = mapped_column(
        ForeignKey("publishing_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[TakedownActionType] = mapped_column(
        db_enum(TakedownActionType, "takedown_action_type"), nullable=False
    )
    status: Mapped[TakedownActionStatus] = mapped_column(
        db_enum(TakedownActionStatus, "takedown_action_status"),
        nullable=False,
        default=TakedownActionStatus.PENDING,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    executed_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
