from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import get_sessionmaker
from app.discovery import pipeline
from app.tasks.celery_app import celery_app
from app.tasks.locks import advisory_lock

log = logging.getLogger(__name__)


def run_locked(name: str, fn: Callable[[Session], dict[str, Any]]) -> dict[str, Any]:
    db = get_sessionmaker()()
    try:
        with advisory_lock(db, name) as got:
            if not got:
                log.warning(
                    "stage already running; skipped", extra={"extra_fields": {"stage": name}}
                )
                return {"skipped": "already running"}
            result = fn(db)
            log.info("stage finished", extra={"extra_fields": {"stage": name, "result": result}})
            return result
    finally:
        db.close()


@celery_app.task(name="ccipa.discovery.scan")
def scan_task() -> dict[str, Any]:
    return run_locked("discovery.scan", pipeline.stage_scan)


@celery_app.task(name="ccipa.discovery.analyse")
def analyse_task() -> dict[str, Any]:
    return run_locked("discovery.analyse", pipeline.stage_analyse)


@celery_app.task(name="ccipa.discovery.rights_and_select")
def rights_and_select_task() -> dict[str, Any]:
    return run_locked("discovery.rights_and_select", pipeline.stage_rights_and_select)
