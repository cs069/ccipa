from __future__ import annotations

from datetime import datetime
from typing import Any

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
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin
from app.models.enums import (
    ContentCategory,
    ContentStatus,
    FactCheckVerdict,
    MediaAssetType,
    ScriptStatus,
    VideoFormat,
    db_enum,
)
from app.models.types import JSONType, TZDateTime


class Content(IdMixin, TimestampMixin, Base):
    """An original English adaptation produced from one source video."""

    __tablename__ = "content"

    source_video_id: Mapped[int] = mapped_column(
        ForeignKey("source_videos.id", ondelete="RESTRICT"), nullable=False
    )
    licence_id: Mapped[int | None] = mapped_column(ForeignKey("licences.id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    topic: Mapped[str | None] = mapped_column(String(300))
    category: Mapped[ContentCategory] = mapped_column(
        db_enum(ContentCategory, "content_category"), nullable=False
    )
    status: Mapped[ContentStatus] = mapped_column(
        db_enum(ContentStatus, "content_status"), nullable=False, default=ContentStatus.DRAFT
    )
    status_reason: Mapped[str | None] = mapped_column(Text)
    source_transcript_zh: Mapped[str | None] = mapped_column(Text)
    source_translation_en: Mapped[str | None] = mapped_column(Text)
    key_facts: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    attribution_text: Mapped[str | None] = mapped_column(Text)
    narration_voice: Mapped[str | None] = mapped_column(String(64))
    narration_style: Mapped[str | None] = mapped_column(String(64))
    narration_speed: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    taken_down_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    takedown_reason: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Produced by the offline demo AI: never publishable.
    is_demo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    ai_provider: Mapped[str | None] = mapped_column(String(32))

    scripts: Mapped[list[Script]] = relationship(back_populates="content")

    __table_args__ = (
        # One adaptation per source video; regenerate scripts rather than duplicate content.
        UniqueConstraint("source_video_id"),
        Index("ix_content_status", "status"),
        CheckConstraint("narration_speed >= 0.5 AND narration_speed <= 2.0", name="speed_range"),
    )


class Script(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "scripts"

    content_id: Mapped[int] = mapped_column(
        ForeignKey("content.id", ondelete="CASCADE"), nullable=False
    )
    format: Mapped[VideoFormat] = mapped_column(
        db_enum(VideoFormat, "video_format"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[ScriptStatus] = mapped_column(
        db_enum(ScriptStatus, "script_status"), nullable=False, default=ScriptStatus.DRAFT
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    hook: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    conclusion: Mapped[str] = mapped_column(Text, nullable=False)
    # Visual cues / scene plan used by the renderer.
    scene_plan: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    description: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list, server_default=text("'[]'")
    )
    review_notes: Mapped[str | None] = mapped_column(Text)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_duration_seconds: Mapped[int | None] = mapped_column(Integer)
    # Similarity to the translated source narration (0-1); high values are rejected.
    source_similarity: Mapped[float | None] = mapped_column(Float)
    model: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(TZDateTime())

    content: Mapped[Content] = relationship(back_populates="scripts")

    __table_args__ = (
        UniqueConstraint("content_id", "format", "version"),
        Index(
            "uq_scripts_one_approved_per_format",
            "content_id",
            "format",
            unique=True,
            postgresql_where=text("status = 'approved'"),
            sqlite_where=text("status = 'approved'"),
        ),
    )


class FactCheckResult(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "fact_check_results"

    content_id: Mapped[int] = mapped_column(
        ForeignKey("content.id", ondelete="CASCADE"), nullable=False, index=True
    )
    script_id: Mapped[int | None] = mapped_column(
        ForeignKey("scripts.id", ondelete="CASCADE"), index=True
    )
    claim: Mapped[str] = mapped_column(Text, nullable=False)
    verdict: Mapped[FactCheckVerdict] = mapped_column(
        db_enum(FactCheckVerdict, "fact_check_verdict"), nullable=False
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text)
    # [{"title": ..., "url": ..., "publisher": ..., "kind": "primary|academic|institution"}]
    references: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    model: Mapped[str | None] = mapped_column(String(100))
    overridden_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
    )


class MediaAsset(IdMixin, CreatedAtMixin, Base):
    """Any file in object storage that belongs to the pipeline."""

    __tablename__ = "media_assets"

    content_id: Mapped[int | None] = mapped_column(
        ForeignKey("content.id", ondelete="CASCADE"), index=True
    )
    source_video_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_videos.id", ondelete="CASCADE"), index=True
    )
    # Licence covering third-party footage / music used in this asset.
    licence_id: Mapped[int | None] = mapped_column(ForeignKey("licences.id", ondelete="RESTRICT"))
    asset_type: Mapped[MediaAssetType] = mapped_column(
        db_enum(MediaAssetType, "media_asset_type"), nullable=False
    )
    format: Mapped[VideoFormat | None] = mapped_column(db_enum(VideoFormat, "video_format"))
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    origin: Mapped[str | None] = mapped_column(String(64))  # generated | licensed | source
    attribution_text: Mapped[str | None] = mapped_column(Text)
    asset_metadata: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("storage_key"),
        Index("ix_media_assets_sha256", "sha256"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
    )


class Subtitle(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "subtitles"

    content_id: Mapped[int] = mapped_column(
        ForeignKey("content.id", ondelete="CASCADE"), nullable=False, index=True
    )
    script_id: Mapped[int | None] = mapped_column(ForeignKey("scripts.id", ondelete="SET NULL"))
    video_asset_id: Mapped[int] = mapped_column(
        ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False
    )
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    file_format: Mapped[str] = mapped_column(String(8), nullable=False)  # srt | vtt
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    is_burned_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint("video_asset_id", "language", "file_format"),
        CheckConstraint("file_format IN ('srt', 'vtt')", name="file_format_valid"),
    )


class Thumbnail(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "thumbnails"

    content_id: Mapped[int] = mapped_column(
        ForeignKey("content.id", ondelete="CASCADE"), nullable=False, index=True
    )
    image_asset_id: Mapped[int] = mapped_column(
        ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False
    )
    format: Mapped[VideoFormat] = mapped_column(
        db_enum(VideoFormat, "video_format"), nullable=False
    )
    title_text: Mapped[str] = mapped_column(String(120), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    is_selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint("image_asset_id"),
        Index(
            "uq_thumbnails_one_selected_per_format",
            "content_id",
            "format",
            unique=True,
            postgresql_where=text("is_selected"),
            sqlite_where=text("is_selected"),
        ),
    )
