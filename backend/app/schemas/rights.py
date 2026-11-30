from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import EmailStr, Field, field_validator

from app.models.enums import ComplaintStatus, Platform, RightsCheckContext, RightsStatus
from app.schemas.common import ORMModel


class ComplaintCreate(ORMModel):
    source_video_id: int | None = None
    content_id: int | None = None
    emergency: bool = False
    complainant_name: str = Field(min_length=1, max_length=200)
    complainant_email: EmailStr | None = None
    complainant_organisation: str | None = Field(default=None, max_length=200)
    received_via: Literal["email", "platform", "form", "other"]
    platform_reference: str | None = Field(default=None, max_length=200)
    claim_details: str = Field(min_length=5, max_length=20000)
    received_at: datetime | None = None

    @field_validator("received_at")
    @classmethod
    def _tz(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("received_at must include a timezone")
        return v


class ComplaintResolve(ORMModel):
    notes: str = Field(min_length=5, max_length=5000)


class ComplaintUphold(ComplaintResolve):
    # Deleting uploads is irreversible; it must be requested explicitly.
    delete_uploads: bool = False


class ComplaintRead(ORMModel):
    id: int
    source_video_id: int | None
    content_id: int | None
    status: ComplaintStatus
    emergency: bool
    complainant_name: str
    complainant_email: str | None
    complainant_organisation: str | None
    received_via: str
    platform_reference: str | None
    claim_details: str
    evidence_sha256: str | None
    received_at: datetime
    resolved_at: datetime | None
    resolution_notes: str | None
    handled_by_id: int | None
    created_at: datetime


class RightsEvaluateRequest(ORMModel):
    source_video_id: int
    platform: Platform | None = None
    territory: str | None = Field(default=None, pattern=r"^([A-Z]{2}|WORLDWIDE)$")


class RightsCheckRead(ORMModel):
    id: int
    source_video_id: int
    licence_id: int | None
    content_id: int | None
    publishing_job_id: int | None
    context: RightsCheckContext
    platform: Platform | None
    territory: str | None
    status: RightsStatus
    results: dict[str, Any]
    reasons: list[str]
    engine_version: str
    checked_at: datetime
