from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.urls import UnsafeUrlError, validate_public_http_url
from app.models.enums import ContentCategory, SourceType
from app.schemas.common import ORMModel

# Credentials are never stored in the database: a source config may only *name*
# an environment variable, and only within this prefix, so a source cannot be
# pointed at SECRET_KEY or other application secrets.
CREDENTIALS_ENV_RE = re.compile(r"^CCIPA_SOURCE_[A-Z0-9_]{1,64}$")


class _StrictConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RssConfig(_StrictConfig):
    language: str = Field(default="zh", max_length=16)
    max_items: int = Field(default=50, ge=1, le=200)


class ApiConfigBase(_StrictConfig):
    format: Literal["json", "rss"] = "json"
    auth: Literal["none", "bearer", "header"] = "none"
    credentials_env_var: str | None = None
    auth_header: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    # Dotted path to the item list in a JSON response, e.g. "data.videos".
    items_path: str | None = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9_.]+$")
    # Maps CCIPA field -> feed field, e.g. {"external_id": "vid", "title": "name"}.
    field_map: dict[str, str] = Field(default_factory=dict)
    language: str = Field(default="zh", max_length=16)
    max_items: int = Field(default=50, ge=1, le=200)

    @field_validator("credentials_env_var")
    @classmethod
    def _env(cls, v: str | None) -> str | None:
        if v is not None and not CREDENTIALS_ENV_RE.match(v):
            raise ValueError("credentials_env_var must look like CCIPA_SOURCE_<NAME>")
        return v

    @field_validator("field_map")
    @classmethod
    def _fields(cls, v: dict[str, str]) -> dict[str, str]:
        allowed = {
            "external_id",
            "url",
            "title",
            "description",
            "published_at",
            "duration_seconds",
            "thumbnail_url",
            "creator_id",
            "media_url",
        }
        unknown = set(v) - allowed
        if unknown:
            raise ValueError(f"unknown field_map keys: {sorted(unknown)}")
        return v

    @model_validator(mode="after")
    def _auth(self) -> ApiConfigBase:
        if self.auth != "none" and not self.credentials_env_var:
            raise ValueError("credentials_env_var is required when auth is not 'none'")
        if self.auth == "header" and not self.auth_header:
            raise ValueError("auth_header is required when auth is 'header'")
        return self


class CreatorApiConfig(ApiConfigBase):
    pass


class PartnerFeedConfig(ApiConfigBase):
    partner_name: str | None = Field(default=None, max_length=200)


class ManualConfig(_StrictConfig):
    pass


CONFIG_MODELS: dict[SourceType, type[_StrictConfig]] = {
    SourceType.RSS: RssConfig,
    SourceType.CREATOR_API: CreatorApiConfig,
    SourceType.PARTNER_FEED: PartnerFeedConfig,
    SourceType.MANUAL: ManualConfig,
}

# Partner feeds may aggregate several creators; every other type belongs to one creator.
CREATOR_REQUIRED = {SourceType.RSS, SourceType.CREATOR_API, SourceType.MANUAL}


def validate_config(source_type: SourceType, config: dict[str, Any]) -> dict[str, Any]:
    model = CONFIG_MODELS[source_type]
    return model.model_validate(config).model_dump(exclude_none=True)


def _url(v: str) -> str:
    try:
        return validate_public_http_url(v)
    except UnsafeUrlError as exc:
        raise ValueError(str(exc)) from exc


class SourceCreate(ORMModel):
    creator_id: int | None = None
    name: str = Field(min_length=1, max_length=200)
    source_type: SourceType
    url: str = Field(max_length=2048)
    config: dict[str, Any] = Field(default_factory=dict)
    default_category: ContentCategory | None = None
    reliability_score: float = Field(default=0.5, ge=0, le=1)
    scan_interval_minutes: int = Field(default=1440, ge=15, le=10080)

    @field_validator("url")
    @classmethod
    def _v_url(cls, v: str) -> str:
        return _url(v)

    @model_validator(mode="after")
    def _type_rules(self) -> SourceCreate:
        if self.source_type in CREATOR_REQUIRED and self.creator_id is None:
            raise ValueError(f"creator_id is required for {self.source_type.value} sources")
        self.config = validate_config(self.source_type, self.config)
        return self


class SourceUpdate(ORMModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    url: str | None = Field(default=None, max_length=2048)
    config: dict[str, Any] | None = None
    default_category: ContentCategory | None = None
    reliability_score: float | None = Field(default=None, ge=0, le=1)
    scan_interval_minutes: int | None = Field(default=None, ge=15, le=10080)
    is_active: bool | None = None

    @field_validator("url")
    @classmethod
    def _v_url(cls, v: str | None) -> str | None:
        return None if v is None else _url(v)


class SourceRead(ORMModel):
    id: int
    creator_id: int | None
    name: str
    source_type: SourceType
    url: str
    config: dict[str, Any]
    default_category: ContentCategory | None
    reliability_score: float
    scan_interval_minutes: int
    is_active: bool
    last_scanned_at: datetime | None
    last_scan_status: str | None
    last_scan_error: str | None
    consecutive_failures: int
    created_at: datetime
    updated_at: datetime
