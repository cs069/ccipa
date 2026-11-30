"""Celery application and the daily schedule (Asia/Kolkata by default).

Run:
    celery -A app.tasks.celery_app worker -Q default,media -l info
    celery -A app.tasks.celery_app beat -l info
"""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

settings = get_settings()
broker = settings.celery_broker_url or settings.redis_url or "memory://"

celery_app = Celery(
    "ccipa",
    broker=broker,
    include=[
        "app.tasks.discovery",
        "app.tasks.rights",
        "app.tasks.production",
        "app.tasks.publishing",
        "app.tasks.analytics",
    ],
)
celery_app.conf.update(
    timezone=settings.timezone,
    enable_utc=True,
    task_default_queue="default",
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_reject_on_worker_lost=True,
    task_time_limit=60 * 60,
    task_soft_time_limit=55 * 60,
    broker_connection_retry_on_startup=True,
    result_backend=None,
    task_ignore_result=True,
    task_routes={"ccipa.media.*": {"queue": "media"}},
)

# Each stage only processes what the previous stage approved, and is safe to re-run.
celery_app.conf.beat_schedule = {
    "scan-sources-0600": {
        "task": "ccipa.discovery.scan",
        "schedule": crontab(hour=6, minute=0),
    },
    "analyse-new-videos-0700": {
        "task": "ccipa.discovery.analyse",
        "schedule": crontab(hour=7, minute=0),
    },
    "expire-licences-hourly": {
        "task": "ccipa.rights.expire_licences",
        "schedule": crontab(minute=5),
    },
    "retry-takedowns-every-15-min": {
        "task": "ccipa.rights.retry_takedowns",
        "schedule": crontab(minute="*/15"),
    },
    "rights-precheck-and-select-0800": {
        "task": "ccipa.discovery.rights_and_select",
        "schedule": crontab(hour=8, minute=0),
    },
    "prepare-content-and-scripts-0900": {
        "task": "ccipa.production.prepare",
        "schedule": crontab(hour=9, minute=0),
    },
    "fact-check-scripts-1000": {
        "task": "ccipa.production.fact_check",
        "schedule": crontab(hour=10, minute=0),
    },
    # Also every 30 minutes until 21:00, so scripts approved during the day get rendered.
    "render-videos-1100": {
        "task": "ccipa.media.render",
        "schedule": crontab(hour="11-21", minute="0,30"),
    },
    # Publication slots start at 13:00 (PUBLISH_SLOTS); due jobs are picked up within 5 min.
    "publish-due-jobs-every-5-min": {
        "task": "ccipa.publishing.run_due",
        "schedule": crontab(minute="*/5"),
    },
    "recover-stuck-uploads-hourly": {
        "task": "ccipa.publishing.recover_stuck",
        "schedule": crontab(minute=40),
    },
    "collect-analytics-2330": {
        "task": "ccipa.analytics.collect",
        "schedule": crontab(hour=23, minute=30),
    },
}
