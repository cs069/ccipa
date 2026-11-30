from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.analytics import collector
from app.tasks.celery_app import celery_app
from app.tasks.discovery import run_locked


def _collect_recent(db) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    today = datetime.now(UTC).date()
    # Platform analytics settle over ~48 h, so refresh the last three days.
    return {
        str(d): collector.collect(db, d)
        for d in (today - timedelta(days=3), today - timedelta(days=2), today - timedelta(days=1))
    }


@celery_app.task(name="ccipa.analytics.collect")
def collect_task() -> dict[str, Any]:
    return run_locked("analytics.collect", _collect_recent)
