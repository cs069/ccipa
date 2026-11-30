from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TimestampMixin
from app.models.enums import ContentCategory, SourceType, SourceVideoStatus, db_enum
from app.models.types import JSONType, TZDateTime

if TYPE_CHECKING:
    from app.models.rights import Licence


class Creator(IdMixin, TimestampMixin, Base):
    """A rights holder (Chinese creator, studio or licensing partner)."""

    __tablename__ = "creators"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    name_zh: Mapped[str | None] = mapped_column(String(200))
    # Platform + handle identify the creator on their home platform (e.g. bilibili:12345).
    home_platform: Mapped[str | None] = mapped_column(String(64))
    platform_handle: Mapped[str | None] = mapped_column(String(200))
    contact_name: Mapped[str | None] = mapped_column(String(200))
    contact_email: Mapped[str | None] = mapped_column(String(320))
    website_url: Mapped[str | None] = mapped_column(String(2048))
    country_code: Mapped[str | None] = mapped_column(String(2))
    reliability_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    sources: Mapped[list[Source]] = relationship(back_populates="creator")
    licences: Mapped[list[Licence]] = relationship(back_populates="creator")

    __table_args__ = (
        UniqueConstraint("home_platform", "platform_handle"),
        CheckConstraint(
            "reliability_score >= 0 AND reliability_score <= 1", name="reliability_range"
        ),
        Index("ix_creators_name", "name"),
    )


class Source(IdMixin, TimestampMixin, Base):
    """A feed or API endpoint from which videos are discovered."""

    __tablename__ = "sources"

    creator_id: Mapped[int | None] = mapped_column(
        ForeignKey("creators.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_type: Mapped[SourceType] = mapped_column(
        db_enum(SourceType, "source_type"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    # Connector-specific settings (no secrets: credentials are referenced by env var name).
    config: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    default_category: Mapped[ContentCategory | None] = mapped_column(
        db_enum(ContentCategory, "content_category")
    )
    reliability_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    scan_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=1440)
    last_scanned_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    last_scan_status: Mapped[str | None] = mapped_column(String(32))
    last_scan_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # HTTP validators from the last successful fetch, for conditional GET.
    http_etag: Mapped[str | None] = mapped_column(String(512))
    http_last_modified: Mapped[str | None] = mapped_column(String(128))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    creator: Mapped[Creator | None] = relationship(back_populates="sources")
    videos: Mapped[list[SourceVideo]] = relationship(back_populates="source")

    __table_args__ = (
        UniqueConstraint("source_type", "url"),
        CheckConstraint(
            "reliability_score >= 0 AND reliability_score <= 1", name="reliability_range"
        ),
        CheckConstraint("scan_interval_minutes >= 15", name="scan_interval_min"),
        Index("ix_sources_active", "is_active"),
    )


class SourceVideo(IdMixin, TimestampMixin, Base):
    """A video discovered on a source. Never itself published."""

    __tablename__ = "source_videos"

    source_id: Mapped[int] = mapped_column(
        ForeignKey("sources.id", ondelete="RESTRICT"), nullable=False
    )
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title_original: Mapped[str] = mapped_column(Text, nullable=False)
    title_en: Mapped[str | None] = mapped_column(Text)
    description_original: Mapped[str | None] = mapped_column(Text)
    description_en: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="zh")
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    discovered_at: Mapped[datetime] = mapped_column(
        TZDateTime(), server_default=func.now(), nullable=False
    )
    thumbnail_url: Mapped[str | None] = mapped_column(String(2048))
    # Normalised-metadata hash for cross-source duplicate detection.
    content_fingerprint: Mapped[str | None] = mapped_column(String(64))
    # Perceptual hash of the video (computed once media is fetched), 64-bit.
    perceptual_hash: Mapped[int | None] = mapped_column(BigInteger)
    duplicate_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_videos.id", ondelete="SET NULL")
    )
    category: Mapped[ContentCategory | None] = mapped_column(
        db_enum(ContentCategory, "content_category")
    )
    educational_score: Mapped[float | None] = mapped_column(Float)
    reliability_score: Mapped[float | None] = mapped_column(Float)
    selection_score: Mapped[float | None] = mapped_column(Float)
    status: Mapped[SourceVideoStatus] = mapped_column(
        db_enum(SourceVideoStatus, "source_video_status"),
        nullable=False,
        default=SourceVideoStatus.DISCOVERED,
    )
    status_reason: Mapped[str | None] = mapped_column(Text)
    selected_for_date: Mapped[datetime | None] = mapped_column(TZDateTime())
    raw_metadata: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    source: Mapped[Source] = relationship(back_populates="videos")
    duplicate_of: Mapped[SourceVideo | None] = relationship(remote_side="SourceVideo.id")

    __table_args__ = (
        UniqueConstraint("source_id", "external_id"),
        Index("ix_source_videos_fingerprint", "content_fingerprint"),
        Index("ix_source_videos_status", "status"),
        Index("ix_source_videos_discovered_at", "discovered_at"),
        Index("ix_source_videos_selected_for_date", "selected_for_date"),
        CheckConstraint(
            "educational_score IS NULL OR (educational_score >= 0 AND educational_score <= 1)",
            name="educational_score_range",
        ),
    )
