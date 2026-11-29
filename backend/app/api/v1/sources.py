from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, EditorUser, RequestMeta
from app.models import Source
from app.models.enums import SourceType
from app.schemas.common import Page
from app.schemas.source import SourceCreate, SourceRead, SourceUpdate
from app.services import audit, sources
from app.services.common import paginate

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("", response_model=Page[SourceRead])
def list_sources(
    db: DbSession,
    _: CurrentUser,
    creator_id: int | None = None,
    source_type: SourceType | None = None,
    is_active: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[SourceRead]:
    rows, total = paginate(db, sources.list_stmt(creator_id, source_type, is_active), limit, offset)
    return Page(
        items=[SourceRead.model_validate(s) for s in rows], total=total, limit=limit, offset=offset
    )


@router.post("", response_model=SourceRead, status_code=status.HTTP_201_CREATED)
def create_source(db: DbSession, user: EditorUser, meta: RequestMeta, body: SourceCreate) -> Source:
    source = sources.create(db, body.model_dump(), user.id)
    audit.record(
        db,
        "source.created",
        actor=user,
        entity_type="source",
        entity_id=source.id,
        details={
            "name": source.name,
            "type": source.source_type.value,
            "url": source.url,
            "creator_id": source.creator_id,
        },
        **meta,
    )
    db.commit()
    return source


@router.get("/{source_id}", response_model=SourceRead)
def get_source(db: DbSession, _: CurrentUser, source_id: int) -> Source:
    return sources.get(db, source_id)


@router.patch("/{source_id}", response_model=SourceRead)
def update_source(
    db: DbSession, user: EditorUser, meta: RequestMeta, source_id: int, body: SourceUpdate
) -> Source:
    source = sources.get(db, source_id)
    diff = sources.update(db, source, body.model_dump(exclude_unset=True))
    if diff:
        audit.record(
            db,
            "source.updated",
            actor=user,
            entity_type="source",
            entity_id=source.id,
            details={"changes": diff},
            **meta,
        )
    db.commit()
    return source
