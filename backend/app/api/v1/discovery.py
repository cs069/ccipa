from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import AdminUser, CurrentUser, DbSession, EditorUser, RequestMeta
from app.core.config import get_settings
from app.discovery import pipeline
from app.discovery.scanner import scan_source
from app.discovery.selection import day_window
from app.models import SourceVideo
from app.models.enums import SourceVideoStatus
from app.schemas.source_video import SourceVideoRead
from app.services import audit, sources
from app.tasks.locks import advisory_lock

router = APIRouter(tags=["discovery"])

Stage = Literal["scan", "analyse", "select", "all"]


class TodayRead(BaseModel):
    day: str
    timezone: str
    limit: int
    selected: list[SourceVideoRead]
    status_counts: dict[str, int]


@router.post("/sources/{source_id}/scan")
def scan_one_source(
    db: DbSession, user: EditorUser, meta: RequestMeta, source_id: int
) -> dict[str, Any]:
    """Scan one source now (same rules as the 06:00 run)."""
    source = sources.get(db, source_id)
    audit.record(
        db, "source.scan_requested", actor=user, entity_type="source", entity_id=source.id, **meta
    )
    db.commit()
    return scan_source(db, source).as_dict()


@router.post("/discovery/run/{stage}")
def run_stage(db: DbSession, user: AdminUser, meta: RequestMeta, stage: Stage) -> dict[str, Any]:
    """Run a pipeline stage now, e.g. for local testing without Celery."""
    audit.record(db, "discovery.run_requested", actor=user, details={"stage": stage}, **meta)
    db.commit()
    fns = {
        "scan": pipeline.stage_scan,
        "analyse": pipeline.stage_analyse,
        "select": pipeline.stage_rights_and_select,
        "all": pipeline.run_all,
    }
    with advisory_lock(db, f"discovery.{stage}") as got:
        if not got:
            return {"skipped": "already running"}
        return fns[stage](db)


@router.get("/discovery/today", response_model=TodayRead)
def today(db: DbSession, _: CurrentUser) -> TodayRead:
    now = datetime.now(UTC)
    start, end, day = day_window(now)
    selected = db.scalars(
        select(SourceVideo)
        .where(SourceVideo.selected_for_date >= start, SourceVideo.selected_for_date < end)
        .order_by(SourceVideo.selection_score.desc().nulls_last())
    ).all()
    counts = dict(
        db.execute(select(SourceVideo.status, func.count()).group_by(SourceVideo.status)).all()
    )
    s = get_settings()
    return TodayRead(
        day=day,
        timezone=s.timezone,
        limit=s.daily_source_selection_limit,
        selected=[SourceVideoRead.model_validate(v) for v in selected],
        status_counts={st.value: counts.get(st, 0) for st in SourceVideoStatus},
    )
