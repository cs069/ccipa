"""Meta Graph API: Page OAuth, Page video (resumable upload) and Reels publishing, takedown.

NOT yet verified against the live API: test with unpublished (private) uploads first.
Privacy mapping: Facebook has no "unlisted"; private and unlisted both upload the video
unpublished (Page videos: published=false; Reels: video_state=DRAFT).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import PlatformAccount, PublishingJob
from app.models.enums import Platform, PrivacyStatus, PublishTarget
from app.publishing.base import (
    Extras,
    PublishError,
    UploadFile,
    UploadResult,
    account_or_error,
    classify_http,
)
from app.publishing.youtube import transport_trust_env

SCOPES = [
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_posts",
    "pages_read_user_content",
    "read_insights",
    "business_management",
]


def graph(path: str, video: bool = False) -> str:
    host = "graph-video.facebook.com" if video else "graph.facebook.com"
    return f"https://{host}/{get_settings().meta_graph_version}/{path.lstrip('/')}"


def redirect_uri() -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/api/v1/oauth/facebook/callback"


def authorization_url(state: str) -> str:
    s = get_settings()
    if not (s.meta_app_id and s.meta_app_secret):
        raise PublishError(
            "META_APP_ID / META_APP_SECRET are not configured",
            transient=False,
            code="not_configured",
        )
    query = {
        "client_id": s.meta_app_id,
        "redirect_uri": redirect_uri(),
        "state": state,
        "response_type": "code",
        "scope": ",".join(SCOPES),
    }
    return f"https://www.facebook.com/{s.meta_graph_version}/dialog/oauth?{urlencode(query)}"


class FacebookClient:
    name = "facebook"

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    def _req(
        self, method: str, url: str, what: str, timeout: float = 120.0, **kwargs: Any
    ) -> dict[str, Any]:
        try:
            with httpx.Client(
                transport=self.transport,
                trust_env=transport_trust_env(self.transport),
                timeout=httpx.Timeout(timeout, connect=15),
            ) as c:
                resp = c.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise PublishError(
                f"Network error calling Meta: {exc}", transient=True, code="network"
            ) from exc
        if resp.status_code >= 400:
            err = classify_http(resp, what)
            code = (err.payload.get("error") or {}).get("code") if err.payload else None
            if code in (190, 102):  # invalid / expired token
                err.transient, err.code = False, "reauth_required"
            if code in (4, 17, 32, 613):  # rate limits
                err.transient = True
            raise err
        try:
            return resp.json()
        except ValueError:
            return {}

    # ------------------------------------------------------------------ OAuth
    def exchange_code(self, db: Session, code: str, user_id: int | None) -> list[PlatformAccount]:
        s = get_settings()
        short = self._req(
            "GET",
            graph("oauth/access_token"),
            "Meta token exchange",
            params={
                "client_id": s.meta_app_id,
                "client_secret": s.meta_app_secret,
                "redirect_uri": redirect_uri(),
                "code": code,
            },
        )
        long_lived = self._req(
            "GET",
            graph("oauth/access_token"),
            "Meta long-lived token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": s.meta_app_id,
                "client_secret": s.meta_app_secret,
                "fb_exchange_token": short["access_token"],
            },
        )
        pages = self._req(
            "GET",
            graph("me/accounts"),
            "Meta page list",
            params={
                "access_token": long_lived["access_token"],
                "fields": "id,name,access_token,tasks",
            },
        )
        accounts = []
        for page in pages.get("data", []):
            if "CREATE_CONTENT" not in (page.get("tasks") or ["CREATE_CONTENT"]):
                continue
            acct = db.scalars(
                select(PlatformAccount).where(
                    PlatformAccount.platform == Platform.FACEBOOK,
                    PlatformAccount.external_account_id == page["id"],
                )
            ).first()
            if acct is None:
                acct = PlatformAccount(
                    platform=Platform.FACEBOOK,
                    external_account_id=page["id"],
                    display_name=page["name"][:255],
                )
                db.add(acct)
            acct.display_name = page["name"][:255]
            # Page tokens derived from a long-lived user token do not expire.
            acct.access_token = page["access_token"]
            acct.refresh_token = None
            acct.token_expires_at = None
            acct.scopes = SCOPES
            acct.connected_by_id = user_id
            acct.last_error = None
            accounts.append(acct)
        if not accounts:
            raise PublishError(
                "No Facebook Page with content permission was granted",
                transient=False,
                code="no_page",
            )
        db.flush()
        return accounts

    # ------------------------------------------------------------------ upload
    def upload(
        self, db: Session, job: PublishingJob, video: UploadFile, extras: Extras
    ) -> UploadResult:
        account = account_or_error(db, job)
        if not account.access_token:
            raise PublishError(
                "Facebook Page needs to be reconnected", transient=False, code="reauth_required"
            )
        if job.target == PublishTarget.FACEBOOK_REEL:
            return self._reel(db, account, job, video)
        return self._page_video(db, account, job, video, extras)

    def _page_video(
        self,
        db: Session,
        account: PlatformAccount,
        job: PublishingJob,
        video: UploadFile,
        extras: Extras,
    ) -> UploadResult:
        token = account.access_token
        url = graph(f"{account.external_account_id}/videos", video=True)
        # Page-video upload sessions are short-lived: an interrupted upload starts again.
        started = self._req(
            "POST",
            url,
            "Meta upload start",
            data={"access_token": token, "upload_phase": "start", "file_size": str(video.size)},
        )
        session_id, video_id = started["upload_session_id"], started["video_id"]
        start, end = int(started["start_offset"]), int(started["end_offset"])
        job.upload_session_uri = f"{session_id}:{video_id}"
        db.commit()
        with open(video.path, "rb") as fh:
            while start < end:
                fh.seek(start)
                chunk = fh.read(end - start)
                resp = self._req(
                    "POST",
                    url,
                    "Meta upload transfer",
                    timeout=600.0,
                    data={
                        "access_token": token,
                        "upload_phase": "transfer",
                        "upload_session_id": session_id,
                        "start_offset": str(start),
                    },
                    files={"video_file_chunk": ("chunk", chunk, "application/octet-stream")},
                )
                start, end = int(resp["start_offset"]), int(resp["end_offset"])
        publish = job.privacy_status == PrivacyStatus.PUBLIC
        self._req(
            "POST",
            url,
            "Meta upload finish",
            data={
                "access_token": token,
                "upload_phase": "finish",
                "upload_session_id": session_id,
                "title": job.title[:255],
                "description": job.description,
                "published": "true" if publish else "false",
            },
        )
        job.external_video_id = str(video_id)
        job.upload_session_uri = None
        db.commit()
        warnings: list[str] = []
        if extras.thumbnail_path:
            try:
                with open(extras.thumbnail_path, "rb") as fh:
                    self._req(
                        "POST",
                        graph(f"{video_id}/thumbnails"),
                        "Meta thumbnail",
                        data={"access_token": token, "is_preferred": "true"},
                        files={"source": ("thumb.jpg", fh.read(), "image/jpeg")},
                    )
            except PublishError as exc:
                warnings.append(f"thumbnail not set: {exc}")
        if extras.subtitle_path:
            try:
                with open(extras.subtitle_path, "rb") as fh:
                    self._req(
                        "POST",
                        graph(f"{video_id}/captions"),
                        "Meta captions",
                        data={"access_token": token, "locale": "en_US"},
                        files={
                            "captions_file": (
                                "captions.en_US.srt",
                                fh.read(),
                                "application/x-subrip",
                            )
                        },
                    )
            except PublishError as exc:
                warnings.append(f"captions not uploaded: {exc}")
        return UploadResult(
            str(video_id),
            f"https://www.facebook.com/{video_id}",
            processing=True,
            warnings=warnings,
        )

    def _reel(
        self, db: Session, account: PlatformAccount, job: PublishingJob, video: UploadFile
    ) -> UploadResult:
        token = account.access_token
        url = graph(f"{account.external_account_id}/video_reels")
        if job.upload_session_uri:
            video_id = job.upload_session_uri
        else:
            started = self._req(
                "POST",
                url,
                "Meta reel start",
                data={"access_token": token, "upload_phase": "start"},
            )
            video_id = started["video_id"]
            job.upload_session_uri = video_id
            db.commit()
        upload_url = (
            f"https://rupload.facebook.com/video-upload/"
            f"{get_settings().meta_graph_version}/{video_id}"
        )
        with open(video.path, "rb") as fh:
            self._req(
                "POST",
                upload_url,
                "Meta reel upload",
                timeout=900.0,
                content=fh.read(),
                headers={
                    "Authorization": f"OAuth {token}",
                    "offset": "0",
                    "file_size": str(video.size),
                },
            )
        state = "PUBLISHED" if job.privacy_status == PrivacyStatus.PUBLIC else "DRAFT"
        self._req(
            "POST",
            url,
            "Meta reel finish",
            data={
                "access_token": token,
                "upload_phase": "finish",
                "video_id": video_id,
                "video_state": state,
                "description": job.description,
            },
        )
        job.external_video_id = str(video_id)
        job.upload_session_uri = None
        db.commit()
        return UploadResult(
            str(video_id), f"https://www.facebook.com/reel/{video_id}", processing=True
        )

    # ------------------------------------------------------------------ takedown
    def make_private(self, db: Session, job: PublishingJob) -> None:
        account = account_or_error(db, job)
        self._req(
            "POST",
            graph(str(job.external_video_id)),
            "Meta unpublish",
            data={"access_token": account.access_token, "published": "false"},
        )

    def delete(self, db: Session, job: PublishingJob) -> None:
        account = account_or_error(db, job)
        try:
            self._req(
                "DELETE",
                graph(str(job.external_video_id)),
                "Meta delete",
                params={"access_token": account.access_token},
            )
        except PublishError as exc:
            if exc.status != 404:
                raise
