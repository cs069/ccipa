from __future__ import annotations

from html import escape
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from app.api.deps import AdminUser, CurrentUser, DbSession, EditorUser, RequestMeta
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.models import Content, PlatformAccount, PublishingJob, User
from app.models.enums import Platform, PublishingJobStatus
from app.publishing import facebook, jobs, oauth, youtube
from app.publishing.base import PublishError
from app.schemas.common import Page
from app.schemas.publishing import (
    PlatformAccountRead,
    PlatformAccountUpdate,
    PublishingJobDetail,
    PublishingJobRead,
    PublishRequest,
)
from app.services import audit
from app.services.common import paginate
from app.tasks.locks import advisory_lock

router = APIRouter(tags=["publishing"])


def _job(db: DbSession, job_id: int) -> PublishingJob:
    job = db.get(PublishingJob, job_id)
    if job is None:
        raise NotFoundError("Publishing job not found")
    return job


# ----------------------------------------------------------------------------- accounts


@router.get("/platform-accounts", response_model=list[PlatformAccountRead])
def list_accounts(db: DbSession, _: CurrentUser) -> list[PlatformAccount]:
    return list(db.scalars(select(PlatformAccount).order_by(PlatformAccount.id)))


@router.patch("/platform-accounts/{account_id}", response_model=PlatformAccountRead)
def update_account(
    db: DbSession, user: AdminUser, meta: RequestMeta, account_id: int, body: PlatformAccountUpdate
) -> PlatformAccount:
    acct = db.get(PlatformAccount, account_id)
    if acct is None:
        raise NotFoundError("Account not found")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(acct, k, v)
    audit.record(
        db,
        "platform_account.updated",
        actor=user,
        entity_type="platform_account",
        entity_id=acct.id,
        details={k: str(v) for k, v in changes.items()},
        **meta,
    )
    db.commit()
    return acct


@router.post("/platform-accounts/sandbox", response_model=list[PlatformAccountRead])
def create_sandbox_accounts(db: DbSession, user: AdminUser) -> list[PlatformAccount]:
    """PUBLISHING_MODE=sandbox only: offline stand-in accounts for local testing."""
    try:
        accounts = jobs.create_sandbox_accounts(db, user)
    except jobs.JobError as exc:
        raise ConflictError(str(exc)) from exc
    db.commit()
    return accounts


# ----------------------------------------------------------------------------- OAuth

_PROVIDERS = {
    "youtube": (youtube, youtube.YouTubeClient),
    "facebook": (facebook, facebook.FacebookClient),
}


@router.get("/oauth/{platform}/start")
def oauth_start(user: AdminUser, platform: Platform) -> dict[str, str]:
    """Returns the official consent-screen URL. Open it in your browser to connect a channel
    or Page. No passwords or cookies are ever handled by CCIPA."""
    module, _client = _PROVIDERS[platform.value]
    try:
        url = module.authorization_url(oauth.make_state(user.id, platform.value))
    except PublishError as exc:
        raise ConflictError(str(exc)) from exc
    return {"authorization_url": url, "redirect_uri": module.redirect_uri()}


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    html = (
        f"<!doctype html><meta charset=utf-8><title>{escape(title)}</title>"
        f"<body style='font-family:sans-serif;max-width:40em;margin:3em auto'>"
        f"<h1>{escape(title)}</h1><p>{escape(body)}</p>"
        "<p>You can close this tab and return to CCIPA.</p></body>"
    )
    return HTMLResponse(html, status_code=status)


@router.get("/oauth/{platform}/callback", response_class=HTMLResponse, include_in_schema=False)
def oauth_callback(
    db: DbSession, platform: Platform, state: str = "", code: str = "", error: str = ""
) -> HTMLResponse:
    if error:
        return _page("Connection cancelled", f"The platform returned: {error[:200]}", 400)
    try:
        user_id = oauth.read_state(state, platform.value)
    except oauth.StateError as exc:
        return _page("Connection failed", str(exc), 400)
    user = db.get(User, user_id)
    if user is None or not user.is_active or user.role.value != "admin":
        return _page("Connection failed", "Only an active admin can connect accounts.", 403)
    if not code:
        return _page("Connection failed", "No authorisation code was returned.", 400)
    _module, client_cls = _PROVIDERS[platform.value]
    try:
        accounts = client_cls().exchange_code(db, code, user.id)
    except PublishError as exc:
        db.rollback()
        return _page("Connection failed", str(exc), 502)
    for a in accounts:
        audit.record(
            db,
            "platform_account.connected",
            actor=user,
            entity_type="platform_account",
            entity_id=a.id,
            details={"platform": platform.value, "name": a.display_name},
        )
    db.commit()
    names = ", ".join(a.display_name for a in accounts)
    return _page(
        "Connected",
        f"Connected {platform.value}: {names}. Uploads stay private until "
        "public publishing is enabled globally and for the account.",
    )


# ----------------------------------------------------------------------------- jobs


@router.post(
    "/content/{content_id}/publish", response_model=list[PublishingJobRead], status_code=201
)
def publish_content(
    db: DbSession, user: EditorUser, meta: RequestMeta, content_id: int, body: PublishRequest
) -> list[PublishingJob]:
    """Schedule uploads into the next free publication slots (private by default)."""
    content = db.get(Content, content_id)
    if content is None:
        raise NotFoundError("Content not found")
    try:
        created = jobs.create_jobs(
            db,
            content,
            user,
            targets=body.targets,
            privacy=body.privacy,
            not_before=body.not_before,
        )
    except jobs.JobError as exc:
        raise ConflictError(str(exc)) from exc
    db.commit()
    return created


@router.get("/publishing-jobs", response_model=Page[PublishingJobRead])
def list_jobs(
    db: DbSession,
    _: CurrentUser,
    status_filter: Annotated[PublishingJobStatus | None, Query(alias="status")] = None,
    content_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[PublishingJobRead]:
    stmt = select(PublishingJob).order_by(
        PublishingJob.scheduled_at.desc().nulls_last(), PublishingJob.id.desc()
    )
    if status_filter:
        stmt = stmt.where(PublishingJob.status == status_filter)
    if content_id:
        stmt = stmt.where(PublishingJob.content_id == content_id)
    rows, total = paginate(db, stmt, limit, offset)
    return Page(
        items=[PublishingJobRead.model_validate(j) for j in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/publishing-jobs/{job_id}", response_model=PublishingJobDetail)
def get_job(db: DbSession, _: CurrentUser, job_id: int) -> PublishingJob:
    return _job(db, job_id)


@router.post("/publishing-jobs/{job_id}/cancel", response_model=PublishingJobRead)
def cancel_job(db: DbSession, user: EditorUser, job_id: int) -> PublishingJob:
    job = _job(db, job_id)
    try:
        jobs.cancel(db, job, user)
    except jobs.JobError as exc:
        raise ConflictError(str(exc)) from exc
    db.commit()
    return job


@router.post("/publishing-jobs/{job_id}/retry", response_model=PublishingJobRead)
def retry_job(db: DbSession, user: AdminUser, job_id: int) -> PublishingJob:
    job = _job(db, job_id)
    try:
        jobs.retry(db, job, user)
    except jobs.JobError as exc:
        raise ConflictError(str(exc)) from exc
    db.commit()
    return job


@router.post("/publishing/run")
def run_publishing(
    db: DbSession, user: AdminUser, meta: RequestMeta, include_future: bool = False
) -> dict[str, Any]:
    """Process due jobs now. include_future=true also runs jobs scheduled later (testing)."""
    audit.record(
        db,
        "publishing.run_requested",
        actor=user,
        details={"include_future": include_future},
        **meta,
    )
    db.commit()
    if include_future and get_settings().is_production:
        raise AppError(
            "include_future is disabled in production", code="forbidden", status_code=403
        )
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC) + (timedelta(days=60) if include_future else timedelta(0))
    with advisory_lock(db, "publishing.run") as got:
        if not got:
            return {"skipped": "already running"}
        return jobs.run_due(db, now=now)
