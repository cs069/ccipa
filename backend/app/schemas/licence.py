from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.models.enums import RightsStatus
from app.schemas.common import ORMModel

LicenceType = Literal[
    "written_agreement", "partner_contract", "platform_licence", "email_permission", "other"
]
WORLDWIDE = "WORLDWIDE"


def _territories(v: list[str]) -> list[str]:
    out: list[str] = []
    for code in v:
        code = code.strip().upper()
        if code != WORLDWIDE and (len(code) != 2 or not code.isalpha()):
            raise ValueError(f"invalid territory {code!r}; use ISO 3166-1 alpha-2 or WORLDWIDE")
        if code not in out:
            out.append(code)
    return out


class _Permissions(ORMModel):
    allow_commercial_use: bool = False
    allow_translation: bool = False
    allow_editing: bool = False
    allow_derivative_works: bool = False
    allow_youtube: bool = False
    allow_facebook: bool = False
    territories_allowed: list[str] = Field(default_factory=list, max_length=300)
    territories_excluded: list[str] = Field(default_factory=list, max_length=300)
    music_cleared: bool = False
    third_party_footage_cleared: bool = False
    attribution_required: bool = True
    attribution_text: str | None = Field(default=None, max_length=2000)

    @field_validator("territories_allowed", "territories_excluded")
    @classmethod
    def _v_territories(cls, v: list[str]) -> list[str]:
        return _territories(v)

    @field_validator("territories_excluded")
    @classmethod
    def _no_worldwide_exclusion(cls, v: list[str]) -> list[str]:
        if WORLDWIDE in v:
            raise ValueError("WORLDWIDE cannot be excluded")
        return v


class LicenceCreate(_Permissions):
    creator_id: int
    source_id: int | None = None
    source_video_id: int | None = None
    reference: str = Field(min_length=1, max_length=200)
    licence_type: LicenceType
    valid_from: datetime
    expires_at: datetime | None = None
    evidence_notes: str | None = Field(default=None, max_length=10000)

    @model_validator(mode="after")
    def _dates(self) -> LicenceCreate:
        if self.valid_from.tzinfo is None or (self.expires_at and self.expires_at.tzinfo is None):
            raise ValueError("dates must include a timezone")
        if self.expires_at is not None and self.expires_at <= self.valid_from:
            raise ValueError("expires_at must be after valid_from")
        return self


class LicenceUpdate(ORMModel):
    """Any field. Changing a rights-relevant field on a VERIFIED licence resets it to PENDING."""

    reference: str | None = Field(default=None, min_length=1, max_length=200)
    licence_type: LicenceType | None = None
    valid_from: datetime | None = None
    expires_at: datetime | None = None
    allow_commercial_use: bool | None = None
    allow_translation: bool | None = None
    allow_editing: bool | None = None
    allow_derivative_works: bool | None = None
    allow_youtube: bool | None = None
    allow_facebook: bool | None = None
    territories_allowed: list[str] | None = Field(default=None, max_length=300)
    territories_excluded: list[str] | None = Field(default=None, max_length=300)
    music_cleared: bool | None = None
    third_party_footage_cleared: bool | None = None
    attribution_required: bool | None = None
    attribution_text: str | None = Field(default=None, max_length=2000)
    evidence_notes: str | None = Field(default=None, max_length=10000)

    @field_validator("territories_allowed", "territories_excluded")
    @classmethod
    def _v_territories(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else _territories(v)

    @field_validator("valid_from", "expires_at")
    @classmethod
    def _tz(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("dates must include a timezone")
        return v


class LicenceRevoke(ORMModel):
    reason: str = Field(min_length=5, max_length=2000)


class LicenceRead(_Permissions):
    id: int
    creator_id: int
    source_id: int | None
    source_video_id: int | None
    reference: str
    licence_type: str
    status: RightsStatus
    valid_from: datetime
    expires_at: datetime | None
    evidence_sha256: str | None
    evidence_notes: str | None
    has_evidence: bool = False
    verified_by_id: int | None
    verified_at: datetime | None
    revoked_at: datetime | None
    revoked_reason: str | None
    created_by_id: int | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _has_evidence(self) -> LicenceRead:
        self.has_evidence = self.evidence_sha256 is not None
        return self
