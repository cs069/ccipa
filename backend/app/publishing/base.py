"""Shared types for platform publishers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from sqlalchemy.orm import Session

from app.models import PlatformAccount, PublishingJob


class PublishError(Exception):
    def __init__(
        self,
        message: str,
        *,
        transient: bool,
        code: str | None = None,
        status: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.transient = transient
        self.code = code
        self.status = status
        self.payload = payload or {}


@dataclass
class UploadFile:
    path: str
    size: int
    mime_type: str


@dataclass
class UploadResult:
    external_id: str
    url: str | None
    processing: bool = False
    payload: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Extras:
    thumbnail_path: str | None = None
    subtitle_path: str | None = None


class Publisher(Protocol):
    name: str

    def upload(
        self, db: Session, job: PublishingJob, video: UploadFile, extras: Extras
    ) -> UploadResult: ...

    def make_private(self, db: Session, job: PublishingJob) -> None: ...

    def delete(self, db: Session, job: PublishingJob) -> None: ...


def classify_http(resp: httpx.Response, what: str) -> PublishError:
    """Map an HTTP error response to a transient or permanent PublishError."""
    try:
        body = resp.json()
    except ValueError:
        body = {"text": resp.text[:500]}
    err = body.get("error") if isinstance(body, dict) else None
    reason = ""
    message = ""
    if isinstance(err, dict):
        message = str(err.get("message") or "")
        errors = err.get("errors") or []
        if errors and isinstance(errors[0], dict):
            reason = str(errors[0].get("reason") or "")
        reason = reason or str(err.get("status") or err.get("code") or "")
        if err.get("is_transient") is True:
            return PublishError(
                f"{what}: {message}",
                transient=True,
                code=reason or "transient",
                status=resp.status_code,
                payload=body,
            )
    transient = (
        resp.status_code >= 500
        or resp.status_code == 429
        or reason in ("quotaExceeded", "rateLimitExceeded", "userRateLimitExceeded", "backendError")
    )
    return PublishError(
        f"{what} failed: HTTP {resp.status_code} {reason} {message}".strip(),
        transient=transient,
        code=reason or f"http_{resp.status_code}",
        status=resp.status_code,
        payload=body if isinstance(body, dict) else {},
    )


def account_or_error(db: Session, job: PublishingJob) -> PlatformAccount:
    account = db.get(PlatformAccount, job.platform_account_id)
    if account is None or not account.is_active:
        raise PublishError(
            "platform account is missing or disabled", transient=False, code="account_inactive"
        )
    return account
