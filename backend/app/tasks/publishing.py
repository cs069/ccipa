from __future__ import annotations

from typing import Any

from app.publishing import jobs
from app.tasks.celery_app import celery_app
from app.tasks.discovery import run_locked


@celery_app.task(name="ccipa.publishing.run_due")
def run_due_task() -> dict[str, Any]:
    return run_locked("publishing.run", jobs.run_due)


@celery_app.task(name="ccipa.publishing.recover_stuck")
def recover_stuck_task() -> dict[str, Any]:
    return run_locked("publishing.recover", lambda db: {"recovered": jobs.recover_stuck(db)})
