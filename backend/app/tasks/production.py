from __future__ import annotations

from typing import Any

from app.production import render, scripting
from app.tasks.celery_app import celery_app
from app.tasks.discovery import run_locked


@celery_app.task(name="ccipa.production.prepare")
def prepare_task() -> dict[str, Any]:
    return run_locked("production.prepare", scripting.stage_prepare)


@celery_app.task(name="ccipa.production.fact_check")
def fact_check_task() -> dict[str, Any]:
    return run_locked("production.fact_check", scripting.stage_fact_check)


@celery_app.task(name="ccipa.media.render")
def render_task() -> dict[str, Any]:
    return run_locked("production.render", render.stage_render)
