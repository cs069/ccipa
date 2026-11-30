from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ConflictError, NotFoundError
from app.models import Source
from app.models.enums import SourceType
from app.schemas.source import validate_config
from app.services import creators
from app.services.common import apply_changes


def get(db: Session, source_id: int) -> Source:
    source = db.get(Source, source_id)
    if source is None:
        raise NotFoundError("Source not found")
    return source


def _check_unique(db: Session, source_type: SourceType, url: str, exclude_id: int | None = None):
    stmt = select(Source.id).where(Source.source_type == source_type, Source.url == url)
    if exclude_id is not None:
        stmt = stmt.where(Source.id != exclude_id)
    if db.scalar(stmt) is not None:
        raise ConflictError("A source of this type with this URL already exists")


def create(db: Session, data: dict[str, Any], created_by_id: int | None) -> Source:
    if data.get("creator_id") is not None:
        creator = creators.get(db, data["creator_id"])
        if not creator.is_active:
            raise AppError("Cannot add a source to an inactive creator", code="creator_inactive")
    _check_unique(db, data["source_type"], data["url"])
    source = Source(**data, created_by_id=created_by_id, is_active=True, consecutive_failures=0)
    db.add(source)
    db.flush()
    return source


def update(db: Session, source: Source, changes: dict[str, Any]) -> dict[str, Any]:
    if "config" in changes and changes["config"] is not None:
        try:
            changes["config"] = validate_config(source.source_type, changes["config"])
        except ValueError as exc:
            raise AppError(
                f"Invalid config: {exc}", code="validation_error", status_code=422
            ) from exc
    if "url" in changes:
        _check_unique(db, source.source_type, changes["url"], exclude_id=source.id)
    if changes.get("is_active") is True and source.creator is not None:
        if not source.creator.is_active:
            raise AppError(
                "Cannot activate a source of an inactive creator", code="creator_inactive"
            )
    diff = apply_changes(
        source, {k: v for k, v in changes.items() if v is not None or k == "default_category"}
    )
    if "is_active" in diff and source.is_active:
        source.consecutive_failures = 0
    return diff


def list_stmt(creator_id: int | None, source_type: SourceType | None, is_active: bool | None):  # type: ignore[no-untyped-def]
    stmt = select(Source).order_by(Source.id)
    if creator_id is not None:
        stmt = stmt.where(Source.creator_id == creator_id)
    if source_type is not None:
        stmt = stmt.where(Source.source_type == source_type)
    if is_active is not None:
        stmt = stmt.where(Source.is_active.is_(is_active))
    return stmt
