"""Publishing jobs: creation, scheduling, the state machine and retries.

State machine
  SCHEDULED -> RIGHTS_CHECK -> UPLOADING -> PUBLISHED | PROCESSING
                    |              |-> RETRY_WAIT (transient, exponential backoff) -> ...
                    |              '-> FAILED (permanent, or attempts exhausted)
                    '-> BLOCKED (rights / policy)
  any queued state -> CANCELLED (by a person) ; published -> TAKEN_DOWN (takedown module)

Safety
* Demo content is never published to a real platform.
* Every attempt re-runs the rights engine for the concrete platform. A public upload needs a
  WORLDWIDE licence. Private / unlisted uploads need the platform permission.
* Public only when ALLOW_PUBLIC_PUBLISHING and the account's own switch are both on;
  otherwise the job is downgraded (to the account default, never above unlisted).
* Idempotency: one job per content + target + account (DB constraint), a stable idempotency
  key, and a job that already has an external video id is never uploaded again.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Content,
    MediaAsset,
    PlatformAccount,
    PublishingJob,
    PublishingResult,
    SourceVideo,
    Subtitle,
    Thumbnail,
    User,
)
from app.models.enums import (
    ContentStatus,
    MediaAssetType,
    Platform,
    PrivacyStatus,
    PublishAttemptOutcome,
    PublishingJobStatus,
    PublishTarget,
    RightsCheckContext,
)
from app.production.scripting import approved_script
from app.publishing.base import Extras, PublishError, UploadFile
from app.publishing.registry import publisher_for
from app.rights.engine import WORLDWIDE, RightsUse, evaluate
from app.services import audit
from app.services.storage import get_storage

log = logging.getLogger(__name__)

DUE_STATUSES = (PublishingJobStatus.SCHEDULED, PublishingJobStatus.RETRY_WAIT)
OPEN_STATUSES = (
    PublishingJobStatus.PENDING,
    PublishingJobStatus.SCHEDULED,
    PublishingJobStatus.RETRY_WAIT,
    PublishingJobStatus.RIGHTS_CHECK,
    PublishingJobStatus.UPLOADING,
)
SANDBOX_PREFIX = "sandbox-"
AI_DISCLOSURE = (
    "Narration and script are AI-assisted and fact-checked; every claim was reviewed before "
    "publication."
)


class JobError(Exception):
    pass


# ----------------------------------------------------------------------------- privacy


def effective_privacy(
    account: PlatformAccount, requested: PrivacyStatus | None
) -> tuple[PrivacyStatus, str | None]:
    """Apply the global and per-account public-publishing switches."""
    want = requested or account.default_privacy or PrivacyStatus.PRIVATE
    if want != PrivacyStatus.PUBLIC:
        return want, None
    s = get_settings()
    if s.allow_public_publishing and account.public_publishing_enabled:
        return PrivacyStatus.PUBLIC, None
    why = (
        "ALLOW_PUBLIC_PUBLISHING is off"
        if not s.allow_public_publishing
        else f"public publishing is not enabled for account {account.display_name}"
    )
    fallback = account.default_privacy
    if fallback == PrivacyStatus.PUBLIC:
        fallback = PrivacyStatus.PRIVATE
    return fallback, f"downgraded to {fallback.value}: {why}"


# ----------------------------------------------------------------------------- slots


def next_slot(db: Session, account: PlatformAccount, after: datetime) -> datetime:
    """First publish slot at/after `after` not already taken by a job on this account."""
    s = get_settings()
    tz = ZoneInfo(s.timezone)
    taken = {
        j.astimezone(UTC).replace(second=0, microsecond=0)
        for j in db.scalars(
            select(PublishingJob.scheduled_at).where(
                PublishingJob.platform_account_id == account.id,
                PublishingJob.status.notin_(
                    [PublishingJobStatus.CANCELLED, PublishingJobStatus.FAILED]
                ),
                PublishingJob.scheduled_at.is_not(None),
            )
        )
    }
    local = after.astimezone(tz)
    for day in range(0, 60):
        d = (local + timedelta(days=day)).date()
        for slot in s.publish_slots:
            hh, mm = (int(x) for x in slot.split(":"))
            candidate = datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz).astimezone(UTC)
            if candidate >= after and candidate not in taken:
                return candidate
    raise JobError("no free publishing slot in the next 60 days")


# ----------------------------------------------------------------------------- creation


def _asset(db: Session, content: Content, target: PublishTarget) -> MediaAsset:
    asset = db.scalars(
        select(MediaAsset)
        .where(
            MediaAsset.content_id == content.id,
            MediaAsset.asset_type == MediaAssetType.RENDERED_VIDEO,
            MediaAsset.format == target.video_format,
        )
        .order_by(MediaAsset.id.desc())
    ).first()
    if asset is None:
        raise JobError(f"no rendered {target.video_format.value} video")
    return asset


def build_description(content: Content, script_description: str | None) -> str:
    parts = [(script_description or "").strip()]
    attribution = (content.attribution_text or "").strip()
    if attribution and attribution not in parts[0]:
        parts.append(attribution)
    parts.append(AI_DISCLOSURE)
    return "\n\n".join(p for p in parts if p)[:4900]


def create_jobs(
    db: Session,
    content: Content,
    user: User | None,
    *,
    targets: list[PublishTarget] | None = None,
    privacy: PrivacyStatus | None = None,
    not_before: datetime | None = None,
) -> list[PublishingJob]:
    if content.status not in (
        ContentStatus.READY,
        ContentStatus.PUBLISHING,
        ContentStatus.PUBLISHED,
    ):
        raise JobError(f"content is {content.status.value}; only READY content can be published")
    sandbox = get_settings().publishing_mode == "sandbox"
    if content.is_demo and not sandbox:
        raise JobError("demo content can never be published to a real platform")
    targets = targets or list(PublishTarget)
    created: list[PublishingJob] = []
    start = max(not_before or datetime.now(UTC), datetime.now(UTC))
    for target in targets:
        accounts = db.scalars(
            select(PlatformAccount)
            .where(PlatformAccount.platform == target.platform, PlatformAccount.is_active.is_(True))
            .order_by(PlatformAccount.id)
        ).all()
        accounts = [
            a for a in accounts if a.external_account_id.startswith(SANDBOX_PREFIX) == sandbox
        ]
        if not accounts:
            raise JobError(
                f"no active {target.platform.value} account is connected"
                + (" (sandbox mode: create sandbox accounts first)" if sandbox else "")
            )
        account = accounts[0]
        existing = db.scalars(
            select(PublishingJob).where(
                PublishingJob.content_id == content.id,
                PublishingJob.target == target,
                PublishingJob.platform_account_id == account.id,
            )
        ).first()
        if existing:
            created.append(existing)
            continue
        script = approved_script(db, content, target.video_format)
        if script is None:
            raise JobError(f"no approved {target.video_format.value} script")
        video = _asset(db, content, target)
        thumb = db.scalars(
            select(Thumbnail).where(
                Thumbnail.content_id == content.id,
                Thumbnail.format == target.video_format,
                Thumbnail.is_selected.is_(True),
            )
        ).first()
        sub = db.scalars(
            select(Subtitle).where(
                Subtitle.video_asset_id == video.id, Subtitle.file_format == "srt"
            )
        ).first()
        eff, note = effective_privacy(account, privacy)
        title = script.title
        tags = list(script.tags)
        if target == PublishTarget.YOUTUBE_SHORT and "#shorts" not in title.lower():
            title = f"{title[:91]} #Shorts"
        key = hashlib.sha256(f"{content.id}:{target.value}:{account.id}".encode()).hexdigest()
        job = PublishingJob(
            content_id=content.id,
            platform_account_id=account.id,
            target=target,
            video_asset_id=video.id,
            thumbnail_id=thumb.id if thumb else None,
            subtitle_id=sub.id if sub else None,
            title=title[:300],
            description=build_description(content, script.description),
            tags=tags,
            privacy_status=eff,
            scheduled_at=next_slot(db, account, start),
            status=PublishingJobStatus.SCHEDULED,
            max_attempts=get_settings().publish_max_attempts,
            idempotency_key=key,
            last_error=note,
            created_by_id=user.id if user else None,
        )
        db.add(job)
        db.flush()
        audit.record(
            db,
            "publishing.job_created",
            actor=user,
            entity_type="publishing_job",
            entity_id=job.id,
            details={
                "target": target.value,
                "privacy": eff.value,
                "scheduled_at": job.scheduled_at.isoformat(),
                "note": note,
            },
        )
        created.append(job)
    if content.status == ContentStatus.READY:
        content.status = ContentStatus.PUBLISHING
    db.flush()
    return created


# ----------------------------------------------------------------------------- execution


@dataclass
class RunReport:
    due: int = 0
    published: int = 0
    retry: int = 0
    failed: int = 0
    blocked: int = 0
    jobs: list[dict[str, Any]] = field(default_factory=list)


def _result(
    db: Session, job: PublishingJob, outcome: PublishAttemptOutcome, started: datetime, **kw: Any
) -> None:
    db.add(
        PublishingResult(
            publishing_job_id=job.id,
            attempt_number=job.attempts,
            outcome=outcome,
            started_at=started,
            **kw,
        )
    )


def _backoff(attempts: int) -> timedelta:
    return timedelta(minutes=min(5 * 2 ** max(0, attempts - 1), 6 * 60))


def _block(db: Session, job: PublishingJob, reason: str) -> None:
    job.status = PublishingJobStatus.BLOCKED
    job.last_error_code = "blocked"
    job.last_error = reason[:2000]
    audit.record(
        db,
        "publishing.job_blocked",
        entity_type="publishing_job",
        entity_id=job.id,
        details={"reason": reason[:500]},
    )


def _finish_content(db: Session, content: Content) -> None:
    jobs = db.scalars(select(PublishingJob).where(PublishingJob.content_id == content.id)).all()
    if (
        jobs
        and all(
            j.status
            in (
                PublishingJobStatus.PUBLISHED,
                PublishingJobStatus.PROCESSING,
                PublishingJobStatus.CANCELLED,
            )
            for j in jobs
        )
        and any(j.status != PublishingJobStatus.CANCELLED for j in jobs)
    ):
        content.status = ContentStatus.PUBLISHED


def publish_job(db: Session, job: PublishingJob, now: datetime | None = None) -> PublishingJob:
    now = now or datetime.now(UTC)
    content = db.get(Content, job.content_id)
    account = db.get(PlatformAccount, job.platform_account_id)
    if content is None or account is None:  # pragma: no cover - FKs
        raise JobError("job references missing rows")
    if job.external_video_id:
        job.status = PublishingJobStatus.PUBLISHED
        return job  # idempotent: already uploaded
    sandbox = get_settings().publishing_mode == "sandbox"
    if content.status in (ContentStatus.BLOCKED, ContentStatus.TAKEN_DOWN):
        _block(db, job, f"content is {content.status.value}")
        return job
    if content.is_demo and not sandbox:
        _block(db, job, "demo content can never be published to a real platform")
        return job
    if account.external_account_id.startswith(SANDBOX_PREFIX) != sandbox:
        _block(db, job, "sandbox accounts only work in sandbox mode and vice versa")
        return job
    if not account.is_active:
        _block(db, job, "platform account is disabled")
        return job

    # Privacy may have to be downgraded if a switch was turned off since scheduling.
    eff, note = effective_privacy(account, job.privacy_status)
    if eff != job.privacy_status:
        job.privacy_status = eff
        job.last_error = note
    job.status = PublishingJobStatus.RIGHTS_CHECK
    video = db.get(SourceVideo, content.source_video_id)
    territory = (
        WORLDWIDE
        if job.privacy_status == PrivacyStatus.PUBLIC
        else (account.territory or WORLDWIDE)
    )
    decision = evaluate(
        db,
        video,
        RightsUse(platform=job.target.platform, territory=territory),
        context=RightsCheckContext.PRE_PUBLISH,
        content=content,
        publishing_job_id=job.id,
    )
    if not decision.allowed:
        _block(db, job, "rights: " + "; ".join(decision.reasons))
        return job

    client = publisher_for(job.target.platform)
    if client is None:
        job.status = PublishingJobStatus.FAILED
        job.last_error_code = "not_configured"
        job.last_error = (
            f"{job.target.platform.value} API credentials are not configured "
            "(see the README: publishing)"
        )
        return job

    job.status = PublishingJobStatus.UPLOADING
    job.attempts += 1
    db.commit()
    started = datetime.now(UTC)
    asset = db.get(MediaAsset, job.video_asset_id)
    storage = get_storage()
    try:
        with contextlib.ExitStack() as stack:
            video_path = stack.enter_context(storage.local_path(asset.storage_key))
            extras = Extras()
            thumb = db.get(Thumbnail, job.thumbnail_id) if job.thumbnail_id else None
            thumb_asset = db.get(MediaAsset, thumb.image_asset_id) if thumb else None
            if thumb_asset:
                extras.thumbnail_path = stack.enter_context(
                    storage.local_path(thumb_asset.storage_key)
                )
            sub = db.get(Subtitle, job.subtitle_id) if job.subtitle_id else None
            if sub:
                extras.subtitle_path = stack.enter_context(storage.local_path(sub.storage_key))
            result = client.upload(
                db,
                job,
                UploadFile(video_path, os.path.getsize(video_path), asset.mime_type),
                extras,
            )
    except PublishError as exc:
        db.rollback()
        job = db.get(PublishingJob, job.id)  # type: ignore[assignment]
        job.last_error_code = exc.code
        job.last_error = str(exc)[:2000]
        outcome = (
            PublishAttemptOutcome.TRANSIENT_ERROR
            if exc.transient
            else PublishAttemptOutcome.PERMANENT_ERROR
        )
        _result(
            db,
            job,
            outcome,
            started,
            http_status=exc.status,
            error_code=exc.code,
            error_message=str(exc)[:2000],
            response_payload=exc.payload,
        )
        if exc.transient and job.attempts < job.max_attempts:
            job.status = PublishingJobStatus.RETRY_WAIT
            job.next_attempt_at = datetime.now(UTC) + _backoff(job.attempts)
        else:
            job.status = PublishingJobStatus.FAILED
            if exc.code == "reauth_required":
                account.last_error = str(exc)[:2000]
        audit.record(
            db,
            "publishing.attempt_failed",
            entity_type="publishing_job",
            entity_id=job.id,
            details={"code": exc.code, "transient": exc.transient, "attempt": job.attempts},
        )
        return job
    job.external_video_id = result.external_id
    job.publication_url = result.url
    job.status = (
        PublishingJobStatus.PROCESSING if result.processing else PublishingJobStatus.PUBLISHED
    )
    job.published_at = datetime.now(UTC)
    job.last_error_code = None
    job.last_error = "; ".join(result.warnings)[:2000] or job.last_error
    _result(
        db,
        job,
        PublishAttemptOutcome.SUCCESS,
        started,
        external_video_id=result.external_id,
        publication_url=result.url,
        response_payload={**result.payload, "warnings": result.warnings},
    )
    audit.record(
        db,
        "publishing.published",
        entity_type="publishing_job",
        entity_id=job.id,
        details={
            "target": job.target.value,
            "privacy": job.privacy_status.value,
            "url": result.url,
        },
    )
    _finish_content(db, content)
    return job


def run_due(db: Session, now: datetime | None = None, limit: int = 20) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    report = RunReport()
    stmt = (
        select(PublishingJob)
        .where(
            PublishingJob.status.in_(DUE_STATUSES),
            PublishingJob.scheduled_at <= now,
            or_(PublishingJob.next_attempt_at.is_(None), PublishingJob.next_attempt_at <= now),
        )
        .order_by(PublishingJob.scheduled_at)
        .limit(limit)
    )
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    jobs = db.scalars(stmt).all()
    report.due = len(jobs)
    for job in jobs:
        try:
            job = publish_job(db, job, now)
        except Exception as exc:  # never leave a job stuck in UPLOADING
            log.exception("publish job crashed", extra={"extra_fields": {"job_id": job.id}})
            db.rollback()
            job = db.get(PublishingJob, job.id)  # type: ignore[assignment]
            job.status = (
                PublishingJobStatus.RETRY_WAIT
                if job.attempts < job.max_attempts
                else PublishingJobStatus.FAILED
            )
            job.next_attempt_at = datetime.now(UTC) + _backoff(job.attempts or 1)
            job.last_error_code = "internal_error"
            job.last_error = f"{type(exc).__name__}: {exc}"[:2000]
        report.jobs.append({"id": job.id, "status": job.status.value})
        if job.status in (PublishingJobStatus.PUBLISHED, PublishingJobStatus.PROCESSING):
            report.published += 1
        elif job.status == PublishingJobStatus.RETRY_WAIT:
            report.retry += 1
        elif job.status == PublishingJobStatus.FAILED:
            report.failed += 1
        elif job.status == PublishingJobStatus.BLOCKED:
            report.blocked += 1
        db.commit()
    return report.__dict__


def recover_stuck(db: Session, older_than: timedelta = timedelta(hours=2)) -> int:
    """Jobs left in UPLOADING/RIGHTS_CHECK by a crashed worker go back to RETRY_WAIT; a saved
    upload session lets YouTube resume where it stopped."""
    cutoff = datetime.now(UTC) - older_than
    stuck = db.scalars(
        select(PublishingJob).where(
            PublishingJob.status.in_(
                [PublishingJobStatus.UPLOADING, PublishingJobStatus.RIGHTS_CHECK]
            ),
            PublishingJob.updated_at < cutoff,
        )
    ).all()
    for job in stuck:
        job.status = PublishingJobStatus.RETRY_WAIT
        job.next_attempt_at = datetime.now(UTC)
        job.last_error = "recovered after worker interruption"
    db.commit()
    return len(stuck)


def cancel(db: Session, job: PublishingJob, user: User) -> PublishingJob:
    if job.status not in (
        PublishingJobStatus.PENDING,
        PublishingJobStatus.SCHEDULED,
        PublishingJobStatus.RETRY_WAIT,
        PublishingJobStatus.BLOCKED,
        PublishingJobStatus.FAILED,
    ):
        raise JobError(f"job is {job.status.value}; it cannot be cancelled")
    job.status = PublishingJobStatus.CANCELLED
    audit.record(
        db, "publishing.job_cancelled", actor=user, entity_type="publishing_job", entity_id=job.id
    )
    return job


def retry(db: Session, job: PublishingJob, user: User) -> PublishingJob:
    if job.status not in (
        PublishingJobStatus.FAILED,
        PublishingJobStatus.BLOCKED,
        PublishingJobStatus.CANCELLED,
    ):
        raise JobError(f"job is {job.status.value}; only failed, blocked or cancelled jobs retry")
    if job.attempts >= job.max_attempts:
        job.max_attempts = min(job.attempts + 3, 20)
    job.status = PublishingJobStatus.RETRY_WAIT
    job.next_attempt_at = datetime.now(UTC)
    job.scheduled_at = min(job.scheduled_at or datetime.now(UTC), datetime.now(UTC))
    audit.record(
        db, "publishing.job_retry", actor=user, entity_type="publishing_job", entity_id=job.id
    )
    return job


def create_sandbox_accounts(db: Session, user: User) -> list[PlatformAccount]:
    if get_settings().publishing_mode != "sandbox":
        raise JobError("sandbox accounts can only be created with PUBLISHING_MODE=sandbox")
    out = []
    for platform, name in (
        (Platform.YOUTUBE, "Sandbox YouTube channel"),
        (Platform.FACEBOOK, "Sandbox Facebook Page"),
    ):
        ext = f"{SANDBOX_PREFIX}{platform.value}"
        acct = db.scalars(
            select(PlatformAccount).where(
                PlatformAccount.platform == platform, PlatformAccount.external_account_id == ext
            )
        ).first()
        if acct is None:
            acct = PlatformAccount(
                platform=platform,
                external_account_id=ext,
                display_name=name,
                connected_by_id=user.id,
            )
            db.add(acct)
        out.append(acct)
    db.flush()
    return out
