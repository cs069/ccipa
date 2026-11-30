from __future__ import annotations

import os
import tempfile
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import select

from app.api.deps import AdminUser, CurrentUser, DbSession, EditorUser, RequestMeta
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.models import Content, FactCheckResult, MediaAsset, Script
from app.models.enums import ContentStatus
from app.production import media, render, scripting
from app.schemas.common import Page
from app.schemas.content import (
    ContentDetail,
    ContentRead,
    FactCheckRead,
    MediaAssetRead,
    NarrationSettings,
    ScriptApprove,
    ScriptEdit,
    ScriptRead,
    ScriptReject,
)
from app.services import audit, source_videos
from app.services.common import paginate
from app.services.storage import LocalStorage, get_storage
from app.tasks.locks import advisory_lock

router = APIRouter(tags=["content"])

ProductionStage = Literal["prepare", "fact_check", "render"]


def _content(db: DbSession, content_id: int) -> Content:
    c = db.get(Content, content_id)
    if c is None:
        raise NotFoundError("Content not found")
    return c


def _script(db: DbSession, script_id: int) -> Script:
    s = db.get(Script, script_id)
    if s is None:
        raise NotFoundError("Script not found")
    return s


def detail(db: DbSession, c: Content) -> ContentDetail:
    scripts = db.scalars(
        select(Script).where(Script.content_id == c.id).order_by(Script.format, Script.version)
    ).all()
    checks = db.scalars(
        select(FactCheckResult)
        .where(FactCheckResult.content_id == c.id)
        .order_by(FactCheckResult.script_id, FactCheckResult.id)
    ).all()
    return ContentDetail.model_validate(
        {
            **ContentRead.model_validate(c).model_dump(),
            "source_transcript_zh": c.source_transcript_zh,
            "source_translation_en": c.source_translation_en,
            "key_facts": c.key_facts,
            "scripts": [ScriptRead.model_validate(s) for s in scripts],
            "fact_checks": [FactCheckRead.model_validate(f) for f in checks],
        }
    )


@router.get("/content", response_model=Page[ContentRead])
def list_content(
    db: DbSession,
    _: CurrentUser,
    status_filter: Annotated[ContentStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ContentRead]:
    stmt = select(Content).order_by(Content.id.desc())
    if status_filter:
        stmt = stmt.where(Content.status == status_filter)
    rows, total = paginate(db, stmt, limit, offset)
    return Page(
        items=[ContentRead.model_validate(c) for c in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/content/{content_id}", response_model=ContentDetail)
def get_content(db: DbSession, _: CurrentUser, content_id: int) -> ContentDetail:
    return detail(db, _content(db, content_id))


@router.post("/source-videos/{video_id}/content", response_model=ContentRead, status_code=201)
def create_content(db: DbSession, user: EditorUser, meta: RequestMeta, video_id: int) -> Content:
    """Start production for a SELECTED video now (the 09:00 run does this automatically)."""
    video = source_videos.get(db, video_id)
    try:
        content = scripting.start_content(db, video, actor=user)
    except scripting.ProductionError as exc:
        raise ConflictError(str(exc)) from exc
    db.commit()
    if content is None:
        raise ConflictError(f"Rights check failed: {video.status_reason}")
    return content


@router.patch("/content/{content_id}/narration", response_model=ContentRead)
def set_narration(
    db: DbSession, user: EditorUser, meta: RequestMeta, content_id: int, body: NarrationSettings
) -> Content:
    c = _content(db, content_id)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(c, k, v)
    audit.record(
        db,
        "content.narration_updated",
        actor=user,
        entity_type="content",
        entity_id=c.id,
        details=changes,
        **meta,
    )
    db.commit()
    return c


@router.post("/content/{content_id}/retry", response_model=ContentRead)
def retry(db: DbSession, user: EditorUser, meta: RequestMeta, content_id: int) -> Content:
    c = _content(db, content_id)
    try:
        scripting.retry_content(db, c)
    except scripting.ProductionError as exc:
        raise ConflictError(str(exc)) from exc
    audit.record(db, "content.retry", actor=user, entity_type="content", entity_id=c.id, **meta)
    db.commit()
    return c


@router.post("/scripts/{script_id}/approve", response_model=ScriptRead)
def approve(
    db: DbSession, user: EditorUser, meta: RequestMeta, script_id: int, body: ScriptApprove
) -> Script:
    s = _script(db, script_id)
    try:
        scripting.approve_script(
            db, s, user, override_reason=body.override_reason, notes=body.notes
        )
    except scripting.ProductionError as exc:
        raise ConflictError(str(exc)) from exc
    audit.record(
        db,
        "script.approved",
        actor=user,
        entity_type="script",
        entity_id=s.id,
        details={"content_id": s.content_id, "override": bool(body.override_reason)},
        **meta,
    )
    db.commit()
    return s


@router.post("/scripts/{script_id}/reject", response_model=ScriptRead)
def reject(
    db: DbSession, user: EditorUser, meta: RequestMeta, script_id: int, body: ScriptReject
) -> Script:
    s = _script(db, script_id)
    try:
        scripting.reject_script(db, s, user, body.notes)
    except scripting.ProductionError as exc:
        raise ConflictError(str(exc)) from exc
    audit.record(
        db,
        "script.rejected",
        actor=user,
        entity_type="script",
        entity_id=s.id,
        details={"notes": body.notes},
        **meta,
    )
    db.commit()
    return s


@router.patch("/scripts/{script_id}", response_model=ScriptRead, status_code=201)
def edit(
    db: DbSession, user: EditorUser, meta: RequestMeta, script_id: int, body: ScriptEdit
) -> Script:
    """Save edits as a new script version. The new version must pass fact-checking again."""
    s = _script(db, script_id)
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise AppError("No changes given", code="validation_error", status_code=422)
    try:
        new = scripting.edit_script(db, s, user, changes)
    except scripting.ProductionError as exc:
        raise ConflictError(str(exc)) from exc
    audit.record(
        db,
        "script.edited",
        actor=user,
        entity_type="script",
        entity_id=new.id,
        details={"from_script_id": s.id, "fields": sorted(changes)},
        **meta,
    )
    db.commit()
    return new


@router.post("/production/run/{stage}")
def run_production_stage(
    db: DbSession, user: AdminUser, meta: RequestMeta, stage: ProductionStage
) -> dict[str, Any]:
    """Run a production stage now (for local testing without Celery)."""
    audit.record(db, "production.run_requested", actor=user, details={"stage": stage}, **meta)
    db.commit()
    fns = {
        "prepare": scripting.stage_prepare,
        "fact_check": scripting.stage_fact_check,
        "render": render.stage_render,
    }
    with advisory_lock(db, f"production.{stage}") as got:
        if not got:
            return {"skipped": "already running"}
        return fns[stage](db)


@router.post("/source-videos/{video_id}/media")
async def upload_source_media(
    db: DbSession,
    user: EditorUser,
    meta: RequestMeta,
    video_id: int,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Upload the licensed source file supplied by the creator (streamed, size-capped and
    validated with FFmpeg)."""
    video = source_videos.get(db, video_id)
    cap = get_settings().media_max_bytes
    with tempfile.TemporaryDirectory(prefix="ccipa-upload-") as tmp:
        path = os.path.join(tmp, "upload.bin")
        total = 0
        with open(path, "wb") as fh:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > cap:
                    raise AppError(
                        f"File larger than {cap} bytes", code="payload_too_large", status_code=413
                    )
                fh.write(chunk)
        if total == 0:
            raise AppError("Empty file", code="invalid_file", status_code=422)
        try:
            asset = media.store_media_file(db, video, path, "manual_upload", file.filename)
        except media.MediaError as exc:
            raise AppError(str(exc), code="invalid_file", status_code=422) from exc
    audit.record(
        db,
        "source_video.media_uploaded",
        actor=user,
        entity_type="source_video",
        entity_id=video.id,
        details={"sha256": asset.sha256, "size": asset.size_bytes},
        **meta,
    )
    db.commit()
    return {
        "media_asset_id": asset.id,
        "sha256": asset.sha256,
        "size_bytes": asset.size_bytes,
        "duration_seconds": asset.duration_seconds,
    }


@router.post("/content/{content_id}/rerender", response_model=ContentRead)
def rerender(db: DbSession, user: EditorUser, meta: RequestMeta, content_id: int) -> Content:
    """Render again (e.g. after changing the narration voice); runs at the next render stage."""
    c = _content(db, content_id)
    try:
        render.rerender(db, c)
    except render.RenderError as exc:
        raise ConflictError(str(exc)) from exc
    audit.record(db, "content.rerender", actor=user, entity_type="content", entity_id=c.id, **meta)
    db.commit()
    return c


@router.get("/content/{content_id}/assets", response_model=list[MediaAssetRead])
def list_assets(db: DbSession, _: CurrentUser, content_id: int) -> list[MediaAsset]:
    _content(db, content_id)
    return list(
        db.scalars(
            select(MediaAsset).where(MediaAsset.content_id == content_id).order_by(MediaAsset.id)
        )
    )


@router.get("/media-assets/{asset_id}/file", response_model=None)
def download_asset(
    db: DbSession, _: CurrentUser, asset_id: int, download: bool = False
) -> Response:
    """Stream a stored file (rendered video, thumbnail, subtitles) for preview."""
    asset = db.get(MediaAsset, asset_id)
    if asset is None or asset.asset_type.value == "licence_evidence":
        raise NotFoundError("Media asset not found")
    storage = get_storage()
    name = asset.storage_key.rsplit("/", 1)[-1]
    disposition = "attachment" if download else "inline"
    headers = {
        "Content-Disposition": f'{disposition}; filename="{name}"',
        "Content-Security-Policy": "default-src 'none'; media-src 'self'; img-src 'self'",
        "Cache-Control": "private, max-age=300",
    }
    if isinstance(storage, LocalStorage):
        with storage.local_path(asset.storage_key) as path:
            return FileResponse(path, media_type=asset.mime_type, headers=headers)
    return Response(storage.get(asset.storage_key), media_type=asset.mime_type, headers=headers)
