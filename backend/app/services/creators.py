from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models import Creator, Licence, Source
from app.models.enums import RightsStatus
from app.services.common import apply_changes


def get(db: Session, creator_id: int) -> Creator:
    creator = db.get(Creator, creator_id)
    if creator is None:
        raise NotFoundError("Creator not found")
    return creator


def _check_unique_handle(
    db: Session, platform: str | None, handle: str | None, exclude_id: int | None = None
) -> None:
    if not platform or not handle:
        return
    stmt = select(Creator.id).where(
        Creator.home_platform == platform, Creator.platform_handle == handle
    )
    if exclude_id is not None:
        stmt = stmt.where(Creator.id != exclude_id)
    if db.scalar(stmt) is not None:
        raise ConflictError("A creator with this platform handle already exists")


def create(db: Session, data: dict[str, Any], created_by_id: int | None) -> Creator:
    _check_unique_handle(db, data.get("home_platform"), data.get("platform_handle"))
    creator = Creator(**data, created_by_id=created_by_id, is_active=True)
    db.add(creator)
    db.flush()
    return creator


def update(db: Session, creator: Creator, changes: dict[str, Any]) -> dict[str, Any]:
    _check_unique_handle(
        db,
        changes.get("home_platform", creator.home_platform),
        changes.get("platform_handle", creator.platform_handle),
        exclude_id=creator.id,
    )
    diff = apply_changes(creator, changes)
    # Deactivating a creator stops discovery from all of their sources.
    if diff.get("is_active", {}).get("new") is False:
        for source in creator.sources:
            source.is_active = False
    return diff


def list_stmt(q: str | None, is_active: bool | None):  # type: ignore[no-untyped-def]
    stmt = select(Creator).order_by(Creator.name, Creator.id)
    if q:
        like = f"%{q.replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(
            or_(
                Creator.name.ilike(like),
                Creator.name_zh.ilike(like),
                Creator.platform_handle.ilike(like),
            )
        )
    if is_active is not None:
        stmt = stmt.where(Creator.is_active.is_(is_active))
    return stmt


def counts(db: Session, creator_ids: list[int]) -> dict[int, tuple[int, int]]:
    """Return {creator_id: (source_count, verified_licence_count)}."""
    if not creator_ids:
        return {}
    sources = dict(
        db.execute(
            select(Source.creator_id, func.count())
            .where(Source.creator_id.in_(creator_ids))
            .group_by(Source.creator_id)
        ).all()
    )
    licences = dict(
        db.execute(
            select(Licence.creator_id, func.count())
            .where(Licence.creator_id.in_(creator_ids), Licence.status == RightsStatus.VERIFIED)
            .group_by(Licence.creator_id)
        ).all()
    )
    return {cid: (sources.get(cid, 0), licences.get(cid, 0)) for cid in creator_ids}
