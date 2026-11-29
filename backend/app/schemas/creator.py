from __future__ import annotations

from datetime import datetime

from pydantic import EmailStr, Field, field_validator

from app.core.urls import UnsafeUrlError, validate_public_http_url
from app.schemas.common import ORMModel


def _url(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    try:
        return validate_public_http_url(v)
    except UnsafeUrlError as exc:
        raise ValueError(str(exc)) from exc


def _country(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    v = v.strip().upper()
    if len(v) != 2 or not v.isalpha():
        raise ValueError("country_code must be an ISO 3166-1 alpha-2 code")
    return v


class _CreatorValidators(ORMModel):
    @field_validator("website_url", check_fields=False)
    @classmethod
    def _v_url(cls, v: str | None) -> str | None:
        return _url(v)

    @field_validator("country_code", check_fields=False)
    @classmethod
    def _v_country(cls, v: str | None) -> str | None:
        return _country(v)


class CreatorBase(_CreatorValidators):
    name: str = Field(min_length=1, max_length=200)
    name_zh: str | None = Field(default=None, max_length=200)
    home_platform: str | None = Field(default=None, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    platform_handle: str | None = Field(default=None, max_length=200)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: EmailStr | None = None
    website_url: str | None = Field(default=None, max_length=2048)
    country_code: str | None = None
    reliability_score: float = Field(default=0.5, ge=0, le=1)
    notes: str | None = Field(default=None, max_length=10000)


class CreatorCreate(CreatorBase):
    pass


class CreatorUpdate(_CreatorValidators):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    name_zh: str | None = Field(default=None, max_length=200)
    home_platform: str | None = Field(default=None, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    platform_handle: str | None = Field(default=None, max_length=200)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: EmailStr | None = None
    website_url: str | None = Field(default=None, max_length=2048)
    country_code: str | None = None
    reliability_score: float | None = Field(default=None, ge=0, le=1)
    notes: str | None = Field(default=None, max_length=10000)
    is_active: bool | None = None


class CreatorRead(CreatorBase):
    id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime
    source_count: int = 0
    verified_licence_count: int = 0
