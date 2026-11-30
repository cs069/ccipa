"""YouTube Data API v3: OAuth tokens, resumable upload, thumbnails, captions, takedown.

NOT yet verified against the live API: test with a private upload on your own channel first.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import PlatformAccount, PublishingJob
from app.models.enums import PublishTarget
from app.publishing.base import (
    Extras,
    PublishError,
    UploadFile,
    UploadResult,
    account_or_error,
    classify_http,
)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",  # captions, updates, delete
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
CHUNK_ALIGN = 256 * 1024


def redirect_uri() -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/api/v1/oauth/youtube/callback"


def authorization_url(state: str) -> str:
    s = get_settings()
    if not (s.google_client_id and s.google_client_secret):
        raise PublishError(
            "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not configured",
            transient=False,
            code="not_configured",
        )
    query = {
        "client_id": s.google_client_id,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(query)}"


class YouTubeClient:
    name = "youtube"

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    def _client(self, timeout: float = 60.0) -> httpx.Client:
        return httpx.Client(
            transport=self.transport,
            timeout=httpx.Timeout(timeout, connect=15),
            trust_env=transport_trust_env(self.transport),
        )

    # ------------------------------------------------------------------ OAuth
    def exchange_code(self, db: Session, code: str, user_id: int | None) -> list[PlatformAccount]:
        s = get_settings()
        with self._client() as c:
            resp = c.post(
                TOKEN_URL,
                data={
                    "code": code,
                    "client_id": s.google_client_id,
                    "client_secret": s.google_client_secret,
                    "redirect_uri": redirect_uri(),
                    "grant_type": "authorization_code",
                },
            )
            if resp.status_code != 200:
                raise classify_http(resp, "Google token exchange")
            tokens = resp.json()
            me = c.get(
                f"{API}/channels",
                params={"part": "snippet", "mine": "true"},
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            )
            if me.status_code != 200:
                raise classify_http(me, "YouTube channel lookup")
        from sqlalchemy import select

        accounts = []
        for item in me.json().get("items", []):
            acct = db.scalars(
                select(PlatformAccount).where(
                    PlatformAccount.platform == "youtube",
                    PlatformAccount.external_account_id == item["id"],
                )
            ).first()
            if acct is None:
                acct = PlatformAccount(
                    platform="youtube",
                    external_account_id=item["id"],
                    display_name=item["snippet"]["title"][:255],
                )
                db.add(acct)
            acct.display_name = item["snippet"]["title"][:255]
            acct.access_token = tokens["access_token"]
            if tokens.get("refresh_token"):
                acct.refresh_token = tokens["refresh_token"]
            acct.token_expires_at = datetime.now(UTC) + timedelta(
                seconds=int(tokens.get("expires_in", 3600)) - 60
            )
            acct.scopes = str(tokens.get("scope", "")).split()
            acct.connected_by_id = user_id
            acct.last_error = None
            accounts.append(acct)
        if not accounts:
            raise PublishError(
                "This Google account has no YouTube channel", transient=False, code="no_channel"
            )
        db.flush()
        return accounts

    def access_token(self, db: Session, account: PlatformAccount, force: bool = False) -> str:
        fresh = account.token_expires_at and account.token_expires_at > datetime.now(UTC)
        if account.access_token and fresh and not force:
            return account.access_token
        if not account.refresh_token:
            raise PublishError(
                "YouTube account needs to be reconnected (no refresh token)",
                transient=False,
                code="reauth_required",
            )
        s = get_settings()
        with self._client() as c:
            resp = c.post(
                TOKEN_URL,
                data={
                    "client_id": s.google_client_id,
                    "client_secret": s.google_client_secret,
                    "refresh_token": account.refresh_token,
                    "grant_type": "refresh_token",
                },
            )
        if resp.status_code != 200:
            err = classify_http(resp, "Google token refresh")
            if resp.status_code in (400, 401):
                account.last_error = "Refresh token rejected: reconnect the channel"
                raise PublishError(account.last_error, transient=False, code="reauth_required")
            raise err
        data = resp.json()
        account.access_token = data["access_token"]
        account.token_expires_at = datetime.now(UTC) + timedelta(
            seconds=int(data.get("expires_in", 3600)) - 60
        )
        db.flush()
        return account.access_token

    def _authed(
        self, db: Session, account: PlatformAccount, method: str, url: str, **kwargs: Any
    ) -> httpx.Response:
        """Request with the account token; refreshes once on 401."""
        for attempt in range(2):
            token = self.access_token(db, account, force=attempt == 1)
            headers = {**kwargs.pop("headers", {}), "Authorization": f"Bearer {token}"}
            with self._client(timeout=kwargs.pop("timeout", 120.0)) as c:
                try:
                    resp = c.request(method, url, headers=headers, **kwargs)
                except httpx.HTTPError as exc:
                    raise PublishError(
                        f"Network error calling YouTube: {exc}", transient=True, code="network"
                    ) from exc
            if resp.status_code != 401:
                return resp
            kwargs["headers"] = {k: v for k, v in headers.items() if k != "Authorization"}
        return resp

    # ------------------------------------------------------------------ upload
    def metadata(self, job: PublishingJob) -> dict[str, Any]:
        s = get_settings()
        status: dict[str, Any] = {
            "privacyStatus": job.privacy_status.value,
            "selfDeclaredMadeForKids": False,
            "embeddable": True,
            "license": "youtube",
        }
        if s.youtube_declare_synthetic_media:
            status["containsSyntheticMedia"] = True
        return {
            "snippet": {
                "title": job.title[:100],
                "description": job.description[:5000],
                "tags": job.tags[:30],
                "categoryId": s.youtube_category_id,
                "defaultLanguage": "en",
                "defaultAudioLanguage": "en",
            },
            "status": status,
        }

    def _start_session(
        self, db: Session, account: PlatformAccount, job: PublishingJob, video: UploadFile
    ) -> str:
        resp = self._authed(
            db,
            account,
            "POST",
            f"{UPLOAD_API}/videos",
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(video.size),
                "X-Upload-Content-Type": video.mime_type,
            },
            content=json.dumps(self.metadata(job)).encode(),
        )
        if resp.status_code != 200 or "location" not in resp.headers:
            raise classify_http(resp, "YouTube upload start")
        return resp.headers["location"]

    def _offset(self, db: Session, account: PlatformAccount, session: str, size: int) -> int | dict:
        """Ask the session how much it already has. Returns bytes received or the final
        video resource if the upload is already complete."""
        resp = self._authed(
            db,
            account,
            "PUT",
            session,
            headers={"Content-Range": f"bytes */{size}", "Content-Length": "0"},
        )
        if resp.status_code in (200, 201):
            return resp.json()
        if resp.status_code == 308:
            rng = resp.headers.get("range")
            return int(rng.split("-")[1]) + 1 if rng else 0
        if resp.status_code in (404, 410):
            return -1  # session expired: start over
        raise classify_http(resp, "YouTube upload status")

    def upload(
        self, db: Session, job: PublishingJob, video: UploadFile, extras: Extras
    ) -> UploadResult:
        account = account_or_error(db, job)
        chunk = max(CHUNK_ALIGN, get_settings().publish_chunk_bytes // CHUNK_ALIGN * CHUNK_ALIGN)
        offset: int | dict = -1
        if job.upload_session_uri:
            offset = self._offset(db, account, job.upload_session_uri, video.size)
        if offset == -1:
            job.upload_session_uri = self._start_session(db, account, job, video)
            db.commit()  # persist the session so a crash can resume it
            offset = 0
        resource: dict | None = offset if isinstance(offset, dict) else None
        with open(video.path, "rb") as fh:
            pos = offset if isinstance(offset, int) else video.size
            while resource is None:
                fh.seek(pos)
                data = fh.read(chunk)
                end = pos + len(data) - 1
                resp = self._authed(
                    db,
                    account,
                    "PUT",
                    job.upload_session_uri,
                    content=data,
                    timeout=600.0,
                    headers={
                        "Content-Length": str(len(data)),
                        "Content-Type": video.mime_type,
                        "Content-Range": f"bytes {pos}-{end}/{video.size}",
                    },
                )
                if resp.status_code in (200, 201):
                    resource = resp.json()
                elif resp.status_code == 308:
                    rng = resp.headers.get("range")
                    pos = int(rng.split("-")[1]) + 1 if rng else 0
                else:
                    raise classify_http(resp, "YouTube upload")
        video_id = resource["id"]
        job.external_video_id = video_id
        job.upload_session_uri = None
        db.commit()
        url = (
            f"https://www.youtube.com/shorts/{video_id}"
            if job.target == PublishTarget.YOUTUBE_SHORT
            else f"https://www.youtube.com/watch?v={video_id}"
        )
        warnings = self._extras(db, account, video_id, extras)
        processing = resource.get("status", {}).get("uploadStatus") == "uploaded"
        return UploadResult(
            video_id,
            url,
            processing=processing,
            payload={"status": resource.get("status", {})},
            warnings=warnings,
        )

    def _extras(
        self, db: Session, account: PlatformAccount, video_id: str, extras: Extras
    ) -> list[str]:
        warnings: list[str] = []
        if extras.thumbnail_path:
            with open(extras.thumbnail_path, "rb") as fh:
                resp = self._authed(
                    db,
                    account,
                    "POST",
                    f"{UPLOAD_API}/thumbnails/set",
                    params={"videoId": video_id},
                    content=fh.read(),
                    headers={"Content-Type": "image/jpeg"},
                )
            if resp.status_code != 200:
                warnings.append(
                    f"thumbnail not set: {classify_http(resp, 'thumbnail')}"
                    " (custom thumbnails need a verified channel)"
                )
        if extras.subtitle_path:
            meta = {
                "snippet": {
                    "videoId": video_id,
                    "language": "en",
                    "name": "English",
                    "isDraft": False,
                }
            }
            with open(extras.subtitle_path, "rb") as fh:
                files = {
                    "metadata": (None, json.dumps(meta), "application/json"),
                    "media": (
                        os.path.basename(extras.subtitle_path),
                        fh.read(),
                        "application/octet-stream",
                    ),
                }
            resp = self._authed(
                db,
                account,
                "POST",
                f"{UPLOAD_API}/captions",
                params={"uploadType": "multipart", "part": "snippet"},
                files=files,
            )
            if resp.status_code != 200:
                warnings.append(f"captions not uploaded: {classify_http(resp, 'captions')}")
        return warnings

    # ------------------------------------------------------------------ takedown
    def make_private(self, db: Session, job: PublishingJob) -> None:
        account = account_or_error(db, job)
        resp = self._authed(
            db,
            account,
            "PUT",
            f"{API}/videos",
            params={"part": "status"},
            json={
                "id": job.external_video_id,
                "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False},
            },
        )
        if resp.status_code != 200:
            raise classify_http(resp, "YouTube make private")

    def delete(self, db: Session, job: PublishingJob) -> None:
        account = account_or_error(db, job)
        resp = self._authed(
            db, account, "DELETE", f"{API}/videos", params={"id": job.external_video_id}
        )
        if resp.status_code not in (204, 404):
            raise classify_http(resp, "YouTube delete")


def transport_trust_env(transport: httpx.BaseTransport | None) -> bool:
    # Honour proxy environment variables only for real network calls.
    return transport is None
