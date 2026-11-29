"""Licence lifecycle: create, edit, attach evidence, verify, revoke.

Rules enforced here (the Phase 4 rights engine relies on them):
* New licences start PENDING; only an explicit verify action makes them VERIFIED.
* Verification requires stored evidence, at least one territory, a future (or open) expiry
  and attribution text when attribution is required.
* Changing any rights-relevant field, or replacing the evidence, of a VERIFIED licence returns
  it to PENDING so that a person re-verifies the new terms.
* REVOKED and EXPIRED licences are immutable; a new licence must be recorded instead.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.files import validate_evidence
from app.models import Licence, Source, SourceVideo, User
from app.models.enums import RightsStatus
from app.services import creators
from app.services.common import apply_changes
from app.services.storage import get_storage, sha256_hex

# Fields that do not affect what the licence permits.
NON_RIGHTS_FIELDS = frozenset({"reference", "evidence_notes"})


class LicenceStateError(AppError):
    status_code = 409
    code = "invalid_licence_state"


def get(db: Session, licence_id: int) -> Licence:
    lic = db.get(Licence, licence_id)
    if lic is None:
        raise NotFoundError("Licence not found")
    return lic


def _check_scope(
    db: Session, creator_id: int, source_id: int | None, source_video_id: int | None
) -> None:
    creators.get(db, creator_id)
    if source_id is not None:
        source = db.get(Source, source_id)
        if source is None:
            raise NotFoundError("Source not found")
        # Partner feeds may carry several creators, so only single-creator sources are checked.
        if source.creator_id is not None and source.creator_id != creator_id:
            raise AppError("Source does not belong to this creator", code="scope_mismatch")
    if source_video_id is not None:
        video = db.get(SourceVideo, source_video_id)
        if video is None:
            raise NotFoundError("Source video not found")
        if source_id is not None and video.source_id != source_id:
            raise AppError("Video does not belong to this source", code="scope_mismatch")
        if video.source.creator_id is not None and video.source.creator_id != creator_id:
            raise AppError("Video does not belong to this creator", code="scope_mismatch")


def create(db: Session, data: dict[str, Any], created_by: User) -> Licence:
    _check_scope(db, data["creator_id"], data.get("source_id"), data.get("source_video_id"))
    lic = Licence(**data, status=RightsStatus.PENDING, created_by_id=created_by.id)
    db.add(lic)
    db.flush()
    return lic


def _ensure_mutable(lic: Licence) -> None:
    if lic.status in (RightsStatus.REVOKED, RightsStatus.EXPIRED):
        raise LicenceStateError(f"A {lic.status.value} licence cannot be changed")


def _reset_verification(lic: Licence) -> bool:
    if lic.status == RightsStatus.VERIFIED:
        lic.status = RightsStatus.PENDING
        lic.verified_at = None
        lic.verified_by_id = None
        return True
    return False


def update(db: Session, lic: Licence, changes: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    _ensure_mutable(lic)
    valid_from = changes.get("valid_from", lic.valid_from)
    expires_at = changes.get("expires_at", lic.expires_at)
    if expires_at is not None and expires_at <= valid_from:
        raise AppError(
            "expires_at must be after valid_from", code="validation_error", status_code=422
        )
    diff = apply_changes(lic, changes)
    reset = bool(set(diff) - NON_RIGHTS_FIELDS) and _reset_verification(lic)
    return diff, reset


def attach_evidence(lic: Licence, data: bytes) -> tuple[str, bool]:
    _ensure_mutable(lic)
    kind = validate_evidence(data, get_settings().max_evidence_upload_bytes)
    digest = sha256_hex(data)
    key = f"licences/{lic.id}/evidence/{digest}.{kind.extension}"
    get_storage().put(key, data, kind.mime_type)
    changed = digest != lic.evidence_sha256
    lic.evidence_storage_key = key
    lic.evidence_sha256 = digest
    reset = changed and _reset_verification(lic)
    return kind.mime_type, reset


def read_evidence(lic: Licence) -> tuple[bytes, str, str]:
    if not lic.evidence_storage_key:
        raise NotFoundError("No evidence has been uploaded for this licence")
    data = get_storage().get(lic.evidence_storage_key)
    if sha256_hex(data) != lic.evidence_sha256:
        raise AppError(
            "Stored evidence failed its integrity check", code="evidence_corrupt", status_code=500
        )
    ext = lic.evidence_storage_key.rsplit(".", 1)[-1]
    mime = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg"}.get(
        ext, "text/plain; charset=utf-8"
    )
    return data, mime, f"licence-{lic.id}-evidence.{ext}"


def verification_problems(lic: Licence, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(UTC)
    problems: list[str] = []
    if not lic.evidence_sha256 or not lic.evidence_storage_key:
        problems.append("licence evidence has not been uploaded")
    if lic.expires_at is not None and lic.expires_at <= now:
        problems.append("licence has already expired")
    if not lic.territories_allowed:
        problems.append("no territory is granted")
    if lic.attribution_required and not (lic.attribution_text or "").strip():
        problems.append("attribution is required but no attribution text is recorded")
    if not (lic.allow_youtube or lic.allow_facebook):
        problems.append("neither YouTube nor Facebook publication is permitted")
    return problems


def verify(lic: Licence, user: User) -> None:
    if lic.status != RightsStatus.PENDING:
        raise LicenceStateError(
            f"Only PENDING licences can be verified (status is {lic.status.value})"
        )
    problems = verification_problems(lic)
    if problems:
        raise AppError(
            "Licence cannot be verified: " + "; ".join(problems),
            code="verification_failed",
            status_code=422,
        )
    lic.status = RightsStatus.VERIFIED
    lic.verified_by_id = user.id
    lic.verified_at = datetime.now(UTC)


def block(lic: Licence) -> None:
    """Mark a PENDING licence as BLOCKED (reviewed and found insufficient)."""
    if lic.status not in (RightsStatus.PENDING, RightsStatus.VERIFIED):
        raise LicenceStateError(f"A {lic.status.value} licence cannot be blocked")
    lic.status = RightsStatus.BLOCKED
    lic.verified_at = None
    lic.verified_by_id = None


def reopen(lic: Licence) -> None:
    """Return a BLOCKED licence to PENDING after its terms or evidence were corrected."""
    if lic.status != RightsStatus.BLOCKED:
        raise LicenceStateError("Only BLOCKED licences can be reopened")
    lic.status = RightsStatus.PENDING


def revoke(lic: Licence, reason: str) -> None:
    if lic.status == RightsStatus.REVOKED:
        raise ConflictError("Licence is already revoked")
    lic.status = RightsStatus.REVOKED
    lic.revoked_at = datetime.now(UTC)
    lic.revoked_reason = reason.strip()


def list_stmt(
    creator_id: int | None, status: RightsStatus | None, expiring_within_days: int | None
):  # type: ignore[no-untyped-def]
    stmt = select(Licence).order_by(Licence.id)
    if creator_id is not None:
        stmt = stmt.where(Licence.creator_id == creator_id)
    if status is not None:
        stmt = stmt.where(Licence.status == status)
    if expiring_within_days is not None:
        horizon = datetime.now(UTC) + timedelta(days=expiring_within_days)
        stmt = stmt.where(Licence.expires_at.is_not(None), Licence.expires_at <= horizon)
    return stmt
