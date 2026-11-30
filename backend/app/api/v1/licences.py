from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Query, Response, UploadFile, status

from app.api.deps import CurrentUser, DbSession, RequestMeta, RightsManager
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.files import FileValidationError
from app.models import Licence
from app.models.enums import RightsStatus
from app.schemas.common import Page
from app.schemas.licence import LicenceCreate, LicenceRead, LicenceRevoke, LicenceUpdate
from app.services import audit, licences
from app.services.common import paginate

router = APIRouter(prefix="/licences", tags=["licences"])

# Fields that may be explicitly cleared with null; all others ignore null.
_NULLABLE = {"expires_at", "attribution_text", "evidence_notes"}


@router.get("", response_model=Page[LicenceRead])
def list_licences(
    db: DbSession,
    _: CurrentUser,
    creator_id: int | None = None,
    status_filter: Annotated[RightsStatus | None, Query(alias="status")] = None,
    expiring_within_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[LicenceRead]:
    stmt = licences.list_stmt(creator_id, status_filter, expiring_within_days)
    rows, total = paginate(db, stmt, limit, offset)
    return Page(
        items=[LicenceRead.model_validate(x) for x in rows], total=total, limit=limit, offset=offset
    )


@router.post("", response_model=LicenceRead, status_code=status.HTTP_201_CREATED)
def create_licence(
    db: DbSession, user: RightsManager, meta: RequestMeta, body: LicenceCreate
) -> Licence:
    lic = licences.create(db, body.model_dump(), user)
    audit.record(
        db,
        "licence.created",
        actor=user,
        entity_type="licence",
        entity_id=lic.id,
        details=body.model_dump(mode="json"),
        **meta,
    )
    db.commit()
    return lic


@router.get("/{licence_id}", response_model=LicenceRead)
def get_licence(db: DbSession, _: CurrentUser, licence_id: int) -> Licence:
    return licences.get(db, licence_id)


@router.patch("/{licence_id}", response_model=LicenceRead)
def update_licence(
    db: DbSession, user: RightsManager, meta: RequestMeta, licence_id: int, body: LicenceUpdate
) -> Licence:
    lic = licences.get(db, licence_id)
    changes = {
        k: v
        for k, v in body.model_dump(exclude_unset=True).items()
        if v is not None or k in _NULLABLE
    }
    diff, reset = licences.update(db, lic, changes)
    if diff:
        audit.record(
            db,
            "licence.updated",
            actor=user,
            entity_type="licence",
            entity_id=lic.id,
            details={"changes": diff, "verification_reset": reset},
            **meta,
        )
    db.commit()
    return lic


@router.post("/{licence_id}/evidence", response_model=LicenceRead)
async def upload_evidence(
    db: DbSession,
    user: RightsManager,
    meta: RequestMeta,
    licence_id: int,
    file: Annotated[UploadFile, File()],
) -> Licence:
    """Attach the signed agreement / permission e-mail (PDF, PNG, JPEG or text)."""
    lic = licences.get(db, licence_id)
    limit = get_settings().max_evidence_upload_bytes
    data = await file.read(limit + 1)  # bounded read also covers chunked uploads
    try:
        mime, reset = licences.attach_evidence(lic, data)
    except FileValidationError as exc:
        raise AppError(str(exc), code="invalid_file", status_code=422) from exc
    audit.record(
        db,
        "licence.evidence_uploaded",
        actor=user,
        entity_type="licence",
        entity_id=lic.id,
        details={
            "sha256": lic.evidence_sha256,
            "mime_type": mime,
            "size_bytes": len(data),
            "verification_reset": reset,
        },
        **meta,
    )
    db.commit()
    return lic


@router.get("/{licence_id}/evidence", response_class=Response)
def download_evidence(
    db: DbSession, user: RightsManager, meta: RequestMeta, licence_id: int
) -> Response:
    lic = licences.get(db, licence_id)
    data, mime, filename = licences.read_evidence(lic)
    audit.record(
        db,
        "licence.evidence_downloaded",
        actor=user,
        entity_type="licence",
        entity_id=lic.id,
        **meta,
    )
    db.commit()
    return Response(
        content=data,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/{licence_id}/verify", response_model=LicenceRead)
def verify_licence(
    db: DbSession, user: RightsManager, meta: RequestMeta, licence_id: int
) -> Licence:
    lic = licences.get(db, licence_id)
    licences.verify(lic, user)
    audit.record(
        db,
        "licence.verified",
        actor=user,
        entity_type="licence",
        entity_id=lic.id,
        details={"evidence_sha256": lic.evidence_sha256},
        **meta,
    )
    db.commit()
    return lic


@router.post("/{licence_id}/block", response_model=LicenceRead)
def block_licence(
    db: DbSession, user: RightsManager, meta: RequestMeta, licence_id: int, body: LicenceRevoke
) -> Licence:
    lic = licences.get(db, licence_id)
    licences.block(lic)
    audit.record(
        db,
        "licence.blocked",
        actor=user,
        entity_type="licence",
        entity_id=lic.id,
        details={"reason": body.reason},
        **meta,
    )
    db.commit()
    return lic


@router.post("/{licence_id}/reopen", response_model=LicenceRead)
def reopen_licence(
    db: DbSession, user: RightsManager, meta: RequestMeta, licence_id: int
) -> Licence:
    lic = licences.get(db, licence_id)
    licences.reopen(lic)
    audit.record(
        db, "licence.reopened", actor=user, entity_type="licence", entity_id=lic.id, **meta
    )
    db.commit()
    return lic


@router.post("/{licence_id}/revoke", response_model=LicenceRead)
def revoke_licence(
    db: DbSession, user: RightsManager, meta: RequestMeta, licence_id: int, body: LicenceRevoke
) -> Licence:
    """Revoke permanently (e.g. creator withdrew permission). Cannot be undone."""
    lic = licences.get(db, licence_id)
    licences.revoke(lic, body.reason)
    audit.record(
        db,
        "licence.revoked",
        actor=user,
        entity_type="licence",
        entity_id=lic.id,
        details={"reason": body.reason},
        **meta,
    )
    # Everything that relied on this licence is re-assessed; live uploads are made private.
    from app.rights.lifecycle import reassess

    reassess(db, lic, "revoked", actor=user)
    db.commit()
    return lic
