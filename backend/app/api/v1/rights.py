from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Query, UploadFile, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, RequestMeta, RightsManager
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.files import FileValidationError
from app.models import CopyrightComplaint, RightsCheck
from app.models.enums import ComplaintStatus, RightsCheckContext
from app.rights import complaints
from app.rights.engine import RightsUse, evaluate
from app.schemas.common import Page
from app.schemas.rights import (
    ComplaintCreate,
    ComplaintRead,
    ComplaintResolve,
    ComplaintUphold,
    RightsCheckRead,
    RightsEvaluateRequest,
)
from app.services import audit, source_videos
from app.services.common import paginate

router = APIRouter(tags=["rights"])


@router.post("/rights/evaluate", response_model=RightsCheckRead)
def evaluate_rights(db: DbSession, user: CurrentUser, body: RightsEvaluateRequest) -> RightsCheck:
    """Run the rights engine now for a video and an intended use (recorded as MANUAL)."""
    video = source_videos.get(db, body.source_video_id)
    decision = evaluate(
        db,
        video,
        RightsUse(platform=body.platform, territory=body.territory),
        context=RightsCheckContext.MANUAL,
        actor=user,
    )
    db.commit()
    if decision.check is None:  # pragma: no cover - evaluate(record=True) always sets it
        raise AppError("Rights check was not recorded", status_code=500)
    return decision.check


@router.get("/rights/checks", response_model=Page[RightsCheckRead])
def list_checks(
    db: DbSession,
    _: CurrentUser,
    source_video_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[RightsCheckRead]:
    stmt = select(RightsCheck).order_by(RightsCheck.checked_at.desc(), RightsCheck.id.desc())
    if source_video_id is not None:
        stmt = stmt.where(RightsCheck.source_video_id == source_video_id)
    rows, total = paginate(db, stmt, limit, offset)
    return Page(
        items=[RightsCheckRead.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/complaints", response_model=Page[ComplaintRead])
def list_complaints(
    db: DbSession,
    _: CurrentUser,
    status_filter: Annotated[ComplaintStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ComplaintRead]:
    rows, total = paginate(db, complaints.list_stmt(status_filter), limit, offset)
    return Page(
        items=[ComplaintRead.model_validate(c) for c in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/complaints", response_model=ComplaintRead, status_code=status.HTTP_201_CREATED)
def create_complaint(
    db: DbSession, user: RightsManager, body: ComplaintCreate
) -> CopyrightComplaint:
    """Record a complaint. Publishing of the affected content stops immediately."""
    c = complaints.create(db, body.model_dump(), user)
    db.commit()
    return c


@router.get("/complaints/{complaint_id}", response_model=ComplaintRead)
def get_complaint(db: DbSession, _: CurrentUser, complaint_id: int) -> CopyrightComplaint:
    return complaints.get(db, complaint_id)


@router.post("/complaints/{complaint_id}/evidence", response_model=ComplaintRead)
async def upload_complaint_evidence(
    db: DbSession,
    user: RightsManager,
    meta: RequestMeta,
    complaint_id: int,
    file: Annotated[UploadFile, File()],
) -> CopyrightComplaint:
    c = complaints.get(db, complaint_id)
    data = await file.read(get_settings().max_evidence_upload_bytes + 1)
    try:
        complaints.attach_evidence(c, data)
    except FileValidationError as exc:
        raise AppError(str(exc), code="invalid_file", status_code=422) from exc
    audit.record(
        db,
        "complaint.evidence_uploaded",
        actor=user,
        entity_type="complaint",
        entity_id=c.id,
        details={"sha256": c.evidence_sha256},
        **meta,
    )
    db.commit()
    return c


@router.post("/complaints/{complaint_id}/emergency-takedown")
def emergency_takedown(db: DbSession, user: RightsManager, complaint_id: int) -> dict:
    """Make every live upload of the affected content private now (reversible)."""
    effects = complaints.emergency_takedown(db, complaints.get(db, complaint_id), user)
    db.commit()
    return effects


@router.post("/complaints/{complaint_id}/review", response_model=ComplaintRead)
def review_complaint(db: DbSession, user: RightsManager, complaint_id: int) -> CopyrightComplaint:
    c = complaints.get(db, complaint_id)
    complaints.start_review(c, user)
    audit.record(db, "complaint.under_review", actor=user, entity_type="complaint", entity_id=c.id)
    db.commit()
    return c


@router.post("/complaints/{complaint_id}/uphold")
def uphold_complaint(
    db: DbSession, user: RightsManager, complaint_id: int, body: ComplaintUphold
) -> dict:
    """Keep the content down. With delete_uploads=true the uploads are deleted (irreversible)."""
    effects = complaints.uphold(
        db, complaints.get(db, complaint_id), user, body.notes, body.delete_uploads
    )
    db.commit()
    return effects


@router.post("/complaints/{complaint_id}/reject", response_model=ComplaintRead)
def reject_complaint(
    db: DbSession, user: RightsManager, complaint_id: int, body: ComplaintResolve
) -> CopyrightComplaint:
    c = complaints.get(db, complaint_id)
    complaints.dismiss(db, c, user, body.notes, ComplaintStatus.REJECTED)
    db.commit()
    return c


@router.post("/complaints/{complaint_id}/withdraw", response_model=ComplaintRead)
def withdraw_complaint(
    db: DbSession, user: RightsManager, complaint_id: int, body: ComplaintResolve
) -> CopyrightComplaint:
    c = complaints.get(db, complaint_id)
    complaints.dismiss(db, c, user, body.notes, ComplaintStatus.WITHDRAWN)
    db.commit()
    return c
