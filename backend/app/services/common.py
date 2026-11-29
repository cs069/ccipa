from __future__ import annotations

from typing import Any, TypeVar

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

T = TypeVar("T")


def paginate(db: Session, stmt: Select[tuple[T]], limit: int, offset: int) -> tuple[list[T], int]:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.limit(limit).offset(offset)).all())
    return rows, total


def apply_changes(obj: object, changes: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Set attributes and return {field: {"old": ..., "new": ...}} for those that changed."""
    diff: dict[str, dict[str, Any]] = {}
    for field, new in changes.items():
        old = getattr(obj, field)
        if old != new:
            setattr(obj, field, new)
            diff[field] = {"old": _jsonable(old), "new": _jsonable(new)}
    return diff


def _jsonable(v: Any) -> Any:
    if hasattr(v, "value"):
        return v.value
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v
