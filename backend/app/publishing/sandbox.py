"""Offline stand-in for YouTube / Facebook (PUBLISHING_MODE=sandbox, local testing only).

It never contacts any platform. "Uploads" are recorded with a sandbox id so the whole
publishing flow (slots, rights re-check, retries, takedowns) can be tried end to end.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.models import PublishingJob
from app.publishing.base import Extras, UploadFile, UploadResult, account_or_error


class SandboxClient:
    name = "sandbox"

    def __init__(self) -> None:
        self.uploaded: list[int] = []
        self.taken_down: list[tuple[str, int]] = []

    def upload(
        self, db: Session, job: PublishingJob, video: UploadFile, extras: Extras
    ) -> UploadResult:
        account_or_error(db, job)
        vid = f"sandbox-{uuid.uuid4().hex[:12]}"
        self.uploaded.append(job.id)
        return UploadResult(
            vid,
            f"sandbox://{job.target.value}/{vid}",
            payload={
                "sandbox": True,
                "bytes": video.size,
                "thumbnail": bool(extras.thumbnail_path),
                "captions": bool(extras.subtitle_path),
            },
        )

    def make_private(self, db: Session, job: PublishingJob) -> None:
        self.taken_down.append(("make_private", job.id))

    def delete(self, db: Session, job: PublishingJob) -> None:
        self.taken_down.append(("delete", job.id))
