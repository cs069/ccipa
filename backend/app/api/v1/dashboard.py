from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.analytics import collector, reports
from app.api.deps import AdminUser, CurrentUser, DbSession, RequestMeta
from app.core.errors import AppError
from app.models import AuditLog
from app.schemas.common import ORMModel, Page
from app.services import audit
from app.services.common import paginate

router = APIRouter(tags=["dashboard & analytics"])


class AuditLogRead(ORMModel):
    id: int
    actor_type: str
    actor_user_id: int | None
    action: str
    entity_type: str | None
    entity_id: str | None
    details: dict[str, Any]
    ip_address: Any | None
    request_id: str | None
    created_at: datetime


class CollectRequest(BaseModel):
    day: date | None = None


def _bad(msg: str) -> AppError:
    return AppError(msg, code="validation_error", status_code=422)


def _respond(report: dict[str, Any], fmt: str, name: str) -> Any:
    if fmt == "csv":
        return PlainTextResponse(
            reports.to_csv(report),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
        )
    return report


@router.get("/dashboard/overview")
def dashboard_overview(db: DbSession, _: CurrentUser) -> dict[str, Any]:
    return reports.overview(db)


@router.get("/analytics/summary", response_model=None)
def analytics_summary(
    db: DbSession,
    _: CurrentUser,
    start: date | None = None,
    end: date | None = None,
    format: Literal["json", "csv"] = "json",  # noqa: A002
) -> Any:
    end = end or datetime.now(UTC).date()
    start = start or end - timedelta(days=29)
    if start > end or (end - start).days > 366:
        raise _bad("start must be before end and the range at most 366 days")
    return _respond(reports.summary(db, start, end), format, f"ccipa-{start}-{end}")


@router.get("/analytics/daily", response_model=None)
def analytics_daily(
    db: DbSession, _: CurrentUser, day: date | None = None, format: Literal["json", "csv"] = "json"
) -> Any:  # noqa: A002
    day = day or (datetime.now(UTC) - timedelta(days=1)).date()
    return _respond(reports.daily(db, day), format, f"ccipa-daily-{day}")


@router.get("/analytics/monthly", response_model=None)
def analytics_monthly(
    db: DbSession, _: CurrentUser, month: str | None = None, format: Literal["json", "csv"] = "json"
) -> Any:  # noqa: A002
    month = month or datetime.now(UTC).strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise _bad("month must be YYYY-MM")
    y, m = (int(x) for x in month.split("-"))
    return _respond(reports.monthly(db, y, m), format, f"ccipa-monthly-{month}")


@router.post("/analytics/collect")
def analytics_collect(
    db: DbSession, user: AdminUser, meta: RequestMeta, body: CollectRequest
) -> dict[str, Any]:
    audit.record(
        db,
        "analytics.collect_requested",
        actor=user,
        details={"day": str(body.day) if body.day else None},
        **meta,
    )
    db.commit()
    return collector.collect(db, body.day)


@router.get("/audit-logs", response_model=Page[AuditLogRead])
def audit_logs(
    db: DbSession,
    _: AdminUser,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[AuditLogRead]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if action:
        stmt = stmt.where(AuditLog.action.startswith(action))
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    rows, total = paginate(db, stmt, limit, offset)
    return Page(
        items=[AuditLogRead.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
