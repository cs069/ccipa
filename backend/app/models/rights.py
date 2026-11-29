from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TimestampMixin
from app.models.enums import Platform, RightsCheckContext, RightsStatus, db_enum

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
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    allow_commercial_use: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_translation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_editing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_derivative_works: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_youtube: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_facebook: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # ISO-3166 alpha-2 codes, or ["WORLDWIDE"]. Empty list = no territory granted.
    territories_allowed: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    territories_excluded: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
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
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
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
    results: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    checked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_rights_checks_video_checked", "source_video_id", "checked_at"),
        Index("ix_rights_checks_job", "publishing_job_id"),
    )
