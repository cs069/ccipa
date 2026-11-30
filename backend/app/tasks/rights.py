from __future__ import annotations

from typing import Any

from app.rights import lifecycle, takedown
from app.tasks.celery_app import celery_app
from app.tasks.discovery import run_locked


@celery_app.task(name="ccipa.rights.expire_licences")
def expire_licences_task() -> dict[str, Any]:
    return run_locked("rights.expire", lambda db: {"expired": lifecycle.expire_licences(db)})


@celery_app.task(name="ccipa.rights.retry_takedowns")
def retry_takedowns_task() -> dict[str, Any]:
    return run_locked("rights.takedowns", lambda db: {"retried": takedown.retry_pending(db)})
