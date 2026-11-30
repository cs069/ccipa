from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import (
    ContentCategory,
    ContentStatus,
    FactCheckVerdict,
    MediaAssetType,
    ScriptStatus,
    VideoFormat,
)
from app.schemas.common import ORMModel


class FactCheckRead(ORMModel):
    id: int
    script_id: int | None
    claim: str
    verdict: FactCheckVerdict
    confidence: float
    explanation: str | None
    references: list[dict[str, Any]]
    model: str | None
    overridden_by_id: int | None
    created_at: datetime


class ScriptRead(ORMModel):
    id: int
    content_id: int
    format: VideoFormat
    version: int
    status: ScriptStatus
    title: str
    hook: str
    body: str
    conclusion: str
    scene_plan: list[dict[str, Any]]
    description: str | None
    tags: list[str]
    word_count: int
    estimated_duration_seconds: int | None
    source_similarity: float | None
    model: str | None
    prompt_version: str | None
    review_notes: str | None
    reviewed_by_id: int | None
    reviewed_at: datetime | None
    created_at: datetime


class ContentRead(ORMModel):
    id: int
    source_video_id: int
    licence_id: int | None
    title: str
    topic: str | None
    category: ContentCategory
    status: ContentStatus
    status_reason: str | None
    attribution_text: str | None
    is_demo: bool
    ai_provider: str | None
    narration_voice: str | None
    narration_style: str | None
    narration_speed: float
    created_at: datetime
    updated_at: datetime


class ContentDetail(ContentRead):
    source_transcript_zh: str | None
    source_translation_en: str | None
    key_facts: list[dict[str, Any]]
    scripts: list[ScriptRead]
    fact_checks: list[FactCheckRead]


class SceneIn(BaseModel):
    narration: str = Field(min_length=1, max_length=2000)
    visual: str = Field(min_length=1, max_length=300)


class ScriptEdit(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=100)
    hook: str | None = Field(default=None, max_length=5000)
    body: str | None = Field(default=None, max_length=50000)
    conclusion: str | None = Field(default=None, max_length=5000)
    scenes: list[SceneIn] | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=4500)
    tags: list[str] | None = Field(default=None, max_length=30)


class ScriptApprove(BaseModel):
    notes: str | None = Field(default=None, max_length=2000)
    override_reason: str | None = Field(default=None, min_length=10, max_length=2000)


class ScriptReject(BaseModel):
    notes: str = Field(min_length=3, max_length=2000)


class NarrationSettings(BaseModel):
    narration_voice: str | None = Field(default=None, max_length=64)
    narration_style: str | None = Field(default=None, max_length=64)
    narration_speed: float | None = Field(default=None, ge=0.5, le=2.0)


class MediaAssetRead(ORMModel):
    id: int
    content_id: int | None
    source_video_id: int | None
    asset_type: MediaAssetType
    format: VideoFormat | None
    storage_key: str
    mime_type: str
    size_bytes: int
    sha256: str
    duration_seconds: float | None
    width: int | None
    height: int | None
    origin: str | None
    asset_metadata: dict[str, Any]
    created_at: datetime
