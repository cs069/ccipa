from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from app.core.urls import UnsafeUrlError, validate_public_http_url
from app.models.enums import ContentCategory, SourceVideoStatus
from app.schemas.common import ORMModel


def _url(v: str | None) -> str | None:
    if v is None:
        return None
    try:
        return validate_public_http_url(v)
    except UnsafeUrlError as exc:
        raise ValueError(str(exc)) from exc


class SourceVideoCreate(ORMModel):
    """Manual registration of a video the creator has authorised."""

    source_id: int
    external_id: str = Field(min_length=1, max_length=255)
    url: str = Field(max_length=2048)
    title_original: str = Field(min_length=1, max_length=1000)
    description_original: str | None = Field(default=None, max_length=20000)
    language: str = Field(default="zh", max_length=16)
    duration_seconds: int | None = Field(default=None, ge=1, le=6 * 3600)
    published_at: datetime | None = None
    thumbnail_url: str | None = Field(default=None, max_length=2048)
    category: ContentCategory | None = None
    # Direct link to the licensed file supplied by the creator (optional; or upload it later).
    media_url: str | None = Field(default=None, max_length=2048)

    @field_validator("url", "thumbnail_url", "media_url")
    @classmethod
    def _v_url(cls, v: str | None) -> str | None:
        return _url(v)


class SourceVideoRead(ORMModel):
    id: int
    source_id: int
    external_id: str
    url: str
    title_original: str
    title_en: str | None
    description_original: str | None
    description_en: str | None
    language: str
    duration_seconds: int | None
    published_at: datetime | None
    discovered_at: datetime
    thumbnail_url: str | None
    content_fingerprint: str | None
    duplicate_of_id: int | None
    category: ContentCategory | None
    educational_score: float | None
    status: SourceVideoStatus
    status_reason: str | None
    raw_metadata: dict[str, Any]
    created_at: datetime
