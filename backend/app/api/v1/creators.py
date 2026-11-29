from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CreatorManager, CurrentUser, DbSession, RequestMeta
from app.models import Creator
from app.schemas.common import Page
from app.schemas.creator import CreatorCreate, CreatorRead, CreatorUpdate
from app.services import audit, creators
from app.services.common import paginate

router = APIRouter(prefix="/creators", tags=["creators"])


def _read(db, creator: Creator) -> CreatorRead:  # type: ignore[no-untyped-def]
    n_sources, n_licences = creators.counts(db, [creator.id])[creator.id]
    return CreatorRead.model_validate(creator).model_copy(
        update={"source_count": n_sources, "verified_licence_count": n_licences}
    )


@router.get("", response_model=Page[CreatorRead])
def list_creators(
    db: DbSession,
    _: CurrentUser,
    q: Annotated[str | None, Query(max_length=100)] = None,
    is_active: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[CreatorRead]:
    rows, total = paginate(db, creators.list_stmt(q, is_active), limit, offset)
    counts = creators.counts(db, [c.id for c in rows])
    items = [
        CreatorRead.model_validate(c).model_copy(
            update={"source_count": counts[c.id][0], "verified_licence_count": counts[c.id][1]}
        )
        for c in rows
    ]
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.post("", response_model=CreatorRead, status_code=status.HTTP_201_CREATED)
def create_creator(
    db: DbSession, user: CreatorManager, meta: RequestMeta, body: CreatorCreate
) -> CreatorRead:
    creator = creators.create(db, body.model_dump(), user.id)
    audit.record(
        db,
        "creator.created",
        actor=user,
        entity_type="creator",
        entity_id=creator.id,
        details={"name": creator.name},
        **meta,
    )
    db.commit()
    return _read(db, creator)


@router.get("/{creator_id}", response_model=CreatorRead)
def get_creator(db: DbSession, _: CurrentUser, creator_id: int) -> CreatorRead:
    return _read(db, creators.get(db, creator_id))


@router.patch("/{creator_id}", response_model=CreatorRead)
def update_creator(
    db: DbSession, user: CreatorManager, meta: RequestMeta, creator_id: int, body: CreatorUpdate
) -> CreatorRead:
    creator = creators.get(db, creator_id)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("name") is None:
        changes.pop("name", None)
    for f in ("reliability_score", "is_active"):
        if f in changes and changes[f] is None:
            changes.pop(f)
    diff = creators.update(db, creator, changes)
    if diff:
        audit.record(
            db,
            "creator.updated",
            actor=user,
            entity_type="creator",
            entity_id=creator.id,
            details={"changes": diff},
            **meta,
        )
    db.commit()
    return _read(db, creator)
