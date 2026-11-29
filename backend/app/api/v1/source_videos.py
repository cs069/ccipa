from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, EditorUser, RequestMeta
from app.models import SourceVideo
from app.models.enums import SourceVideoStatus
from app.schemas.common import Page
from app.schemas.source_video import SourceVideoCreate, SourceVideoRead
from app.services import audit, source_videos
from app.services.common import paginate

router = APIRouter(prefix="/source-videos", tags=["source videos"])


@router.get("", response_model=Page[SourceVideoRead])
def list_source_videos(
    db: DbSession,
    _: CurrentUser,
    source_id: int | None = None,
    status_filter: Annotated[SourceVideoStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[SourceVideoRead]:
    rows, total = paginate(db, source_videos.list_stmt(source_id, status_filter), limit, offset)
    return Page(
        items=[SourceVideoRead.model_validate(v) for v in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=SourceVideoRead, status_code=status.HTTP_201_CREATED)
def register_source_video(
    db: DbSession, user: EditorUser, meta: RequestMeta, body: SourceVideoCreate
) -> SourceVideo:
    """Manually register an authorised video. Registration grants no rights by itself."""
    video = source_videos.register_manual(db, body.model_dump())
    audit.record(
        db,
        "source_video.registered",
        actor=user,
        entity_type="source_video",
        entity_id=video.id,
        details={
            "source_id": video.source_id,
            "external_id": video.external_id,
            "status": video.status.value,
        },
        **meta,
    )
    db.commit()
    return video


@router.get("/{video_id}", response_model=SourceVideoRead)
def get_source_video(db: DbSession, _: CurrentUser, video_id: int) -> SourceVideo:
    return source_videos.get(db, video_id)
