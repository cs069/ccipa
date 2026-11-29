from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.crypto import EncryptedText
from app.models.base import Base, IdMixin, TimestampMixin
from app.models.enums import (
    Platform,
    PrivacyStatus,
    PublishAttemptOutcome,
    PublishingJobStatus,
    PublishTarget,
    db_enum,
)


class PlatformAccount(IdMixin, TimestampMixin, Base):
    """A connected YouTube channel or Facebook Page (official OAuth only)."""

    __tablename__ = "platform_accounts"

    platform: Mapped[Platform] = mapped_column(db_enum(Platform, "platform"), nullable=False)
    external_account_id: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Encrypted at rest with Fernet (see app.core.crypto). Never returned by the API.
    access_token: Mapped[str | None] = mapped_column(EncryptedText)
    refresh_token: Mapped[str | None] = mapped_column(EncryptedText)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Must be explicitly enabled (and the global switch on) before anything goes public.
    public_publishing_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_privacy: Mapped[PrivacyStatus] = mapped_column(
        db_enum(PrivacyStatus, "privacy_status"), nullable=False, default=PrivacyStatus.PRIVATE
    )
    territory: Mapped[str | None] = mapped_column(String(2))  # primary audience country
    daily_upload_quota: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    connected_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    __table_args__ = (UniqueConstraint("platform", "external_account_id"),)


class PublishingJob(IdMixin, TimestampMixin, Base):
    """One upload of one rendered video to one platform target."""

    __tablename__ = "publishing_jobs"

    content_id: Mapped[int] = mapped_column(
        ForeignKey("content.id", ondelete="RESTRICT"), nullable=False
    )
    platform_account_id: Mapped[int] = mapped_column(
        ForeignKey("platform_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    target: Mapped[PublishTarget] = mapped_column(
        db_enum(PublishTarget, "publish_target"), nullable=False
    )
    video_asset_id: Mapped[int] = mapped_column(
        ForeignKey("media_assets.id", ondelete="RESTRICT"), nullable=False
    )
    thumbnail_id: Mapped[int | None] = mapped_column(
        ForeignKey("thumbnails.id", ondelete="SET NULL")
    )
    subtitle_id: Mapped[int | None] = mapped_column(ForeignKey("subtitles.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    privacy_status: Mapped[PrivacyStatus] = mapped_column(
        db_enum(PrivacyStatus, "privacy_status"), nullable=False, default=PrivacyStatus.PRIVATE
    )
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[PublishingJobStatus] = mapped_column(
        db_enum(PublishingJobStatus, "publishing_job_status"),
        nullable=False,
        default=PublishingJobStatus.PENDING,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Resumable-upload session URI (YouTube) / upload session id (Meta), to resume after crashes.
    upload_session_uri: Mapped[str | None] = mapped_column(Text)
    external_video_id: Mapped[str | None] = mapped_column(String(255))
    publication_url: Mapped[str | None] = mapped_column(String(2048))
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    last_error: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Stable key sent to platforms / used locally to make uploads idempotent.
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    results: Mapped[list[PublishingResult]] = relationship(
        back_populates="job", order_by="PublishingResult.attempt_number"
    )

    __table_args__ = (
        # Duplicate-upload prevention: one job per content + target + account.
        UniqueConstraint("content_id", "target", "platform_account_id"),
        UniqueConstraint("idempotency_key"),
        Index(
            "uq_publishing_jobs_external_video",
            "platform_account_id",
            "external_video_id",
            unique=True,
            postgresql_where=text("external_video_id IS NOT NULL"),
        ),
        Index("ix_publishing_jobs_status_next", "status", "next_attempt_at"),
        Index("ix_publishing_jobs_scheduled_at", "scheduled_at"),
        CheckConstraint("attempts >= 0 AND attempts <= max_attempts", name="attempts_range"),
    )


class PublishingResult(IdMixin, Base):
    """Outcome of one upload attempt."""

    __tablename__ = "publishing_results"

    publishing_job_id: Mapped[int] = mapped_column(
        ForeignKey("publishing_jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[PublishAttemptOutcome] = mapped_column(
        db_enum(PublishAttemptOutcome, "publish_attempt_outcome"), nullable=False
    )
    external_video_id: Mapped[str | None] = mapped_column(String(255))
    publication_url: Mapped[str | None] = mapped_column(String(2048))
    http_status: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(Text)
    response_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    job: Mapped[PublishingJob] = relationship(back_populates="results")

    __table_args__ = (UniqueConstraint("publishing_job_id", "attempt_number"),)


class Analytics(IdMixin, Base):
    """Daily metrics snapshot for one published video (official analytics APIs)."""

    __tablename__ = "analytics"

    publishing_job_id: Mapped[int] = mapped_column(
        ForeignKey("publishing_jobs.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[Platform] = mapped_column(db_enum(Platform, "platform"), nullable=False)
    metric_date: Mapped[date] = mapped_column(Date, nullable=False)
    views: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    likes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    comments: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    shares: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    reach: Mapped[int | None] = mapped_column(BigInteger)  # Facebook
    engagement: Mapped[int | None] = mapped_column(BigInteger)  # Facebook
    subscribers_gained: Mapped[int | None] = mapped_column(Integer)  # YouTube
    followers_gained: Mapped[int | None] = mapped_column(Integer)  # Facebook
    watch_time_minutes: Mapped[float | None] = mapped_column(Float)
    average_view_duration_seconds: Mapped[float | None] = mapped_column(Float)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("publishing_job_id", "metric_date"),
        Index("ix_analytics_platform_date", "platform", "metric_date"),
    )
