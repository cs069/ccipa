from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import (
    Platform,
    PrivacyStatus,
    PublishAttemptOutcome,
    PublishingJobStatus,
    PublishTarget,
)
from app.schemas.common import ORMModel


class PlatformAccountRead(ORMModel):
    """Tokens are never returned."""

    id: int
    platform: Platform
    external_account_id: str
    display_name: str
    is_active: bool
    public_publishing_enabled: bool
    default_privacy: PrivacyStatus
    territory: str | None
    token_expires_at: datetime | None
    scopes: list[str]
    last_error: str | None
    created_at: datetime


class PlatformAccountUpdate(BaseModel):
    is_active: bool | None = None
    public_publishing_enabled: bool | None = None
    default_privacy: PrivacyStatus | None = None
    territory: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")


class PublishRequest(BaseModel):
    targets: list[PublishTarget] | None = Field(default=None, min_length=1, max_length=4)
    privacy: PrivacyStatus | None = None
    not_before: datetime | None = None


class PublishingResultRead(ORMModel):
    attempt_number: int
    outcome: PublishAttemptOutcome
    external_video_id: str | None
    publication_url: str | None
    http_status: int | None
    error_code: str | None
    error_message: str | None
    response_payload: dict[str, Any]
    started_at: datetime
    finished_at: datetime


class PublishingJobRead(ORMModel):
    id: int
    content_id: int
    platform_account_id: int
    target: PublishTarget
    video_asset_id: int
    thumbnail_id: int | None
    subtitle_id: int | None
    title: str
    description: str
    tags: list[str]
    privacy_status: PrivacyStatus
    scheduled_at: datetime | None
    status: PublishingJobStatus
    attempts: int
    max_attempts: int
    next_attempt_at: datetime | None
    external_video_id: str | None
    publication_url: str | None
    last_error_code: str | None
    last_error: str | None
    published_at: datetime | None
    created_at: datetime


class PublishingJobDetail(PublishingJobRead):
    results: list[PublishingResultRead]
