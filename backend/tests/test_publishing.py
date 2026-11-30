from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import (
    Content,
    MediaAsset,
    PlatformAccount,
    PublishingJob,
    PublishingResult,
    RightsCheck,
    Script,
    Subtitle,
    Thumbnail,
)
from app.models.enums import (
    ContentStatus,
    MediaAssetType,
    Platform,
    PrivacyStatus,
    PublishingJobStatus,
    PublishTarget,
    RightsCheckContext,
    ScriptStatus,
    SourceVideoStatus,
    VideoFormat,
)
from app.publishing import jobs, oauth
from app.publishing.base import PublishError, UploadResult
from app.publishing.facebook import FacebookClient
from app.publishing.registry import set_publisher
from app.publishing.youtube import YouTubeClient
from app.services.storage import get_storage
from tests.content_helpers import selected_video
from tests.pipeline_helpers import make_account


class FakePublisher:
    name = "fake"

    def __init__(self, errors: list[PublishError] | None = None) -> None:
        self.errors = list(errors or [])
        self.uploads: list[tuple[int, str, bool, bool]] = []

    def upload(self, db, job, video, extras):
        self.uploads.append(
            (
                job.id,
                job.privacy_status.value,
                bool(extras.thumbnail_path),
                bool(extras.subtitle_path),
            )
        )
        if self.errors:
            raise self.errors.pop(0)
        return UploadResult(f"vid-{job.id}", f"https://example.test/{job.id}")

    def make_private(self, db, job):
        pass

    def delete(self, db, job):
        pass


@pytest.fixture
def fake():
    pub = FakePublisher()
    set_publisher(Platform.YOUTUBE, pub)
    set_publisher(Platform.FACEBOOK, pub)
    yield pub
    set_publisher(Platform.YOUTUBE, None)
    set_publisher(Platform.FACEBOOK, None)


def ready_content(db, demo: bool = False, **licence) -> Content:
    video = selected_video(db, **licence)
    video.status = SourceVideoStatus.PRODUCED
    content = Content(
        source_video_id=video.id,
        title="Why is the sky blue?",
        category=video.category,
        status=ContentStatus.READY,
        is_demo=demo,
        attribution_text="Original by 科学实验室",
    )
    db.add(content)
    db.flush()
    storage = get_storage()
    for fmt in VideoFormat:
        db.add(
            Script(
                content_id=content.id,
                format=fmt,
                version=1,
                status=ScriptStatus.APPROVED,
                title="Why is the sky blue?",
                hook="h",
                body="b",
                conclusion="c",
                description="A short explainer.",
                tags=["science", "sky"],
            )
        )
        key = f"content/{content.id}/{fmt.value}/video.mp4"
        storage.put(key, b"\x00\x00\x00\x18ftypmp42" + b"0" * 100, "video/mp4")
        asset = MediaAsset(
            content_id=content.id,
            asset_type=MediaAssetType.RENDERED_VIDEO,
            format=fmt,
            storage_key=key,
            mime_type="video/mp4",
            size_bytes=112,
            sha256="0" * 64,
            origin="generated",
        )
        db.add(asset)
        db.flush()
        storage.put(f"{key}.jpg", b"\xff\xd8\xff" + b"0" * 20, "image/jpeg")
        img = MediaAsset(
            content_id=content.id,
            asset_type=MediaAssetType.THUMBNAIL_IMAGE,
            format=fmt,
            storage_key=f"{key}.jpg",
            mime_type="image/jpeg",
            size_bytes=23,
            sha256="1" * 64,
        )
        db.add(img)
        db.flush()
        db.add(
            Thumbnail(
                content_id=content.id,
                image_asset_id=img.id,
                format=fmt,
                title_text="t",
                width=1280,
                height=720,
                is_selected=True,
            )
        )
        storage.put(f"{key}.srt", b"1\n00:00:00,000 --> 00:00:01,000\nHi\n", "text/plain")
        db.add(
            Subtitle(
                content_id=content.id,
                video_asset_id=asset.id,
                file_format="srt",
                storage_key=f"{key}.srt",
            )
        )
    db.commit()
    return content


def accounts(db):
    return make_account(db, Platform.YOUTUBE), make_account(db, Platform.FACEBOOK)


# ----------------------------------------------------------------------------- policy


def test_effective_privacy_requires_both_switches(db, monkeypatch):
    yt, _ = accounts(db)
    s = get_settings()
    assert jobs.effective_privacy(yt, PrivacyStatus.PUBLIC)[0] == PrivacyStatus.PRIVATE
    monkeypatch.setattr(s, "allow_public_publishing", True)
    eff, note = jobs.effective_privacy(yt, PrivacyStatus.PUBLIC)
    assert eff == PrivacyStatus.PRIVATE and "not enabled for account" in note
    yt.public_publishing_enabled = True
    assert jobs.effective_privacy(yt, PrivacyStatus.PUBLIC) == (PrivacyStatus.PUBLIC, None)
    assert jobs.effective_privacy(yt, PrivacyStatus.UNLISTED)[0] == PrivacyStatus.UNLISTED


def test_next_slot_uses_local_slots_and_skips_taken(db):
    yt, _ = accounts(db)
    tz = ZoneInfo("Asia/Kolkata")
    after = datetime(2026, 12, 1, 14, 0, tzinfo=tz).astimezone(UTC)
    slot = jobs.next_slot(db, yt, after)
    assert slot.astimezone(tz).strftime("%H:%M") == "15:00"
    late = datetime(2026, 12, 1, 22, 0, tzinfo=tz).astimezone(UTC)
    nxt = jobs.next_slot(db, yt, late).astimezone(tz)
    assert (nxt.day, nxt.strftime("%H:%M")) == (2, "13:00")


def test_create_jobs(db):
    content = ready_content(db)
    accounts(db)
    created = jobs.create_jobs(db, content, None)
    db.commit()
    assert len(created) == 4
    assert all(j.privacy_status == PrivacyStatus.PRIVATE for j in created)
    assert all(j.status == PublishingJobStatus.SCHEDULED for j in created)
    short = next(j for j in created if j.target == PublishTarget.YOUTUBE_SHORT)
    assert short.title.endswith("#Shorts")
    assert "Original by 科学实验室" in short.description
    assert "AI-assisted" in short.description
    assert short.thumbnail_id and short.subtitle_id
    # one slot per account: the two YouTube jobs get different times
    yt_slots = {j.scheduled_at for j in created if j.target.platform == Platform.YOUTUBE}
    assert len(yt_slots) == 2
    assert content.status == ContentStatus.PUBLISHING
    again = jobs.create_jobs(db, content, None)
    assert {j.id for j in again} == {j.id for j in created}


def test_demo_content_refused(db):
    content = ready_content(db, demo=True)
    accounts(db)
    with pytest.raises(jobs.JobError, match="demo"):
        jobs.create_jobs(db, content, None)


def test_requires_ready_content_and_accounts(db):
    content = ready_content(db)
    with pytest.raises(jobs.JobError, match="no active youtube account"):
        jobs.create_jobs(db, content, None)
    content.status = ContentStatus.AWAITING_REVIEW
    with pytest.raises(jobs.JobError, match="READY"):
        jobs.create_jobs(db, content, None)


# ----------------------------------------------------------------------------- execution


def _due(db, content, **kw):
    accounts(db)
    created = jobs.create_jobs(db, content, None, **kw)
    db.commit()
    return created


FUTURE = datetime.now(UTC) + timedelta(days=30)


def test_run_due_publishes_and_records(db, fake):
    content = ready_content(db)
    _due(db, content)
    report = jobs.run_due(db, now=FUTURE)
    assert report["published"] == 4
    db.expire_all()
    assert db.get(Content, content.id).status == ContentStatus.PUBLISHED
    assert all(up[2] and up[3] for up in fake.uploads)  # thumbnail + captions passed
    assert len(db.scalars(select(PublishingResult)).all()) == 4
    checks = db.scalars(
        select(RightsCheck).where(RightsCheck.context == RightsCheckContext.PRE_PUBLISH)
    ).all()
    assert len(checks) == 4 and {c.platform for c in checks} == set(Platform)
    # nothing re-uploaded on the next run
    assert jobs.run_due(db, now=FUTURE)["due"] == 0


def test_not_due_yet(db, fake):
    content = ready_content(db)
    _due(db, content, not_before=datetime.now(UTC) + timedelta(days=2))
    assert jobs.run_due(db)["due"] == 0


def test_transient_errors_back_off_then_fail(db, fake):
    content = ready_content(db)
    created = _due(db, content, targets=[PublishTarget.YOUTUBE_LONG])
    job = created[0]
    job.max_attempts = 2
    db.commit()
    fake.errors = [PublishError("quota", transient=True, code="quotaExceeded")] * 2
    jobs.run_due(db, now=FUTURE)
    db.refresh(job)
    assert job.status == PublishingJobStatus.RETRY_WAIT and job.next_attempt_at
    assert job.next_attempt_at > datetime.now(UTC)
    jobs.run_due(db, now=FUTURE + timedelta(days=1))
    db.refresh(job)
    assert job.status == PublishingJobStatus.FAILED and job.attempts == 2


def test_permanent_error_fails_immediately(db, fake):
    content = ready_content(db)
    job = _due(db, content, targets=[PublishTarget.FACEBOOK_VIDEO])[0]
    fake.errors = [PublishError("bad", transient=False, code="invalid")]
    jobs.run_due(db, now=FUTURE)
    db.refresh(job)
    assert job.status == PublishingJobStatus.FAILED and job.attempts == 1
    r = db.scalars(select(PublishingResult)).one()
    assert r.outcome.value == "permanent_error"


def test_rights_block_per_platform(db, fake):
    content = ready_content(db, allow_facebook=False)
    _due(db, content)
    jobs.run_due(db, now=FUTURE)
    statuses = {j.target: j.status for j in db.scalars(select(PublishingJob))}
    assert statuses[PublishTarget.YOUTUBE_LONG] == PublishingJobStatus.PUBLISHED
    assert statuses[PublishTarget.FACEBOOK_REEL] == PublishingJobStatus.BLOCKED
    assert len(fake.uploads) == 2


def test_public_needs_worldwide_licence(db, fake, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_public_publishing", True)
    content = ready_content(db, territories_allowed=["IN"])
    yt, fb = accounts(db)
    yt.public_publishing_enabled = True
    yt.territory = "IN"
    db.commit()
    created = jobs.create_jobs(
        db, content, None, targets=[PublishTarget.YOUTUBE_LONG], privacy=PrivacyStatus.PUBLIC
    )
    db.commit()
    assert created[0].privacy_status == PrivacyStatus.PUBLIC
    jobs.run_due(db, now=FUTURE)
    db.refresh(created[0])
    assert created[0].status == PublishingJobStatus.BLOCKED
    assert "territor" in created[0].last_error


def test_switch_turned_off_after_scheduling_downgrades(db, fake, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "allow_public_publishing", True)
    content = ready_content(db)
    yt, _ = accounts(db)
    yt.public_publishing_enabled = True
    db.commit()
    job = jobs.create_jobs(
        db, content, None, targets=[PublishTarget.YOUTUBE_LONG], privacy=PrivacyStatus.PUBLIC
    )[0]
    db.commit()
    monkeypatch.setattr(s, "allow_public_publishing", False)
    jobs.run_due(db, now=FUTURE)
    db.refresh(job)
    assert job.status == PublishingJobStatus.PUBLISHED
    assert job.privacy_status == PrivacyStatus.PRIVATE
    assert fake.uploads[0][1] == "private"


def test_taken_down_content_blocks_queued_job(db, fake):
    content = ready_content(db)
    job = _due(db, content, targets=[PublishTarget.YOUTUBE_LONG])[0]
    content.status = ContentStatus.TAKEN_DOWN
    db.commit()
    jobs.run_due(db, now=FUTURE)
    db.refresh(job)
    assert job.status == PublishingJobStatus.BLOCKED and not fake.uploads


def test_not_configured_fails_clearly(db):
    content = ready_content(db)
    job = _due(db, content, targets=[PublishTarget.YOUTUBE_LONG])[0]
    jobs.run_due(db, now=FUTURE)
    db.refresh(job)
    assert job.status == PublishingJobStatus.FAILED and job.last_error_code == "not_configured"


def test_recover_stuck(db):
    content = ready_content(db)
    job = _due(db, content, targets=[PublishTarget.YOUTUBE_LONG])[0]
    job.status = PublishingJobStatus.UPLOADING
    db.commit()
    assert jobs.recover_stuck(db, older_than=timedelta(seconds=-1)) == 1
    db.refresh(job)
    assert job.status == PublishingJobStatus.RETRY_WAIT


# ----------------------------------------------------------------------------- YouTube client


class YTServer:
    def __init__(self, size: int, chunk_fail: bool = False) -> None:
        self.size = size
        self.received = 0
        self.calls: list[str] = []
        self.meta: dict | None = None
        self.token_refreshes = 0
        self.thumb = self.captions = False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append(f"{req.method} {url.split('?')[0]}")
        if url.startswith("https://oauth2.googleapis.com/token"):
            self.token_refreshes += 1
            return httpx.Response(200, json={"access_token": "new-token", "expires_in": 3600})
        if req.headers.get("authorization") != "Bearer new-token":
            return httpx.Response(401, json={"error": {"code": 401, "message": "expired"}})
        if "upload/youtube/v3/videos" in url and req.method == "POST":
            self.meta = json.loads(req.content)
            return httpx.Response(200, headers={"Location": "https://upload.example/session/1"})
        if url.startswith("https://upload.example/session/1"):
            rng = req.headers["content-range"]
            if rng.startswith("bytes */"):
                if self.received == 0:
                    return httpx.Response(308)
                return httpx.Response(308, headers={"Range": f"bytes=0-{self.received - 1}"})
            start, rest = rng.split(" ")[1].split("-")
            end = int(rest.split("/")[0])
            assert int(start) == self.received
            self.received = end + 1
            if self.received < self.size:
                return httpx.Response(308, headers={"Range": f"bytes=0-{end}"})
            return httpx.Response(
                200, json={"id": "YT123", "status": {"uploadStatus": "processed"}}
            )
        if "thumbnails/set" in url:
            self.thumb = True
            return httpx.Response(200, json={})
        if "upload/youtube/v3/captions" in url:
            self.captions = b"Hi" in req.content
            return httpx.Response(200, json={"id": "cap"})
        if url.startswith("https://www.googleapis.com/youtube/v3/videos"):
            return httpx.Response(204 if req.method == "DELETE" else 200, json={})
        return httpx.Response(404)


def test_youtube_resumable_upload_with_refresh(db, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", "cid")
    monkeypatch.setattr(s, "google_client_secret", "secret")
    monkeypatch.setattr(s, "publish_chunk_bytes", 256 * 1024)
    content = ready_content(db)
    big = b"x" * (600 * 1024)
    key = (
        db.scalars(
            select(MediaAsset).where(
                MediaAsset.asset_type == MediaAssetType.RENDERED_VIDEO,
                MediaAsset.format == VideoFormat.SHORT,
            )
        )
        .one()
        .storage_key
    )
    get_storage().put(key, big, "video/mp4")
    server = YTServer(len(big))
    set_publisher(Platform.YOUTUBE, YouTubeClient(transport=httpx.MockTransport(server)))
    try:
        accounts(db)
        job = jobs.create_jobs(db, content, None, targets=[PublishTarget.YOUTUBE_SHORT])[0]
        db.commit()
        jobs.run_due(db, now=FUTURE)
    finally:
        set_publisher(Platform.YOUTUBE, None)
    db.refresh(job)
    assert job.status == PublishingJobStatus.PUBLISHED, job.last_error
    assert job.external_video_id == "YT123"
    assert job.publication_url == "https://www.youtube.com/shorts/YT123"
    assert server.received == len(big) and server.token_refreshes >= 1
    assert server.meta["status"]["privacyStatus"] == "private"
    assert server.meta["status"]["selfDeclaredMadeForKids"] is False
    assert server.meta["status"]["containsSyntheticMedia"] is True
    assert server.meta["snippet"]["categoryId"] == "27"
    assert server.thumb and server.captions
    assert job.upload_session_uri is None
    # takedown via the same client
    client = YouTubeClient(transport=httpx.MockTransport(server))
    client.make_private(db, job)
    client.delete(db, job)


def test_youtube_quota_error_is_transient(db):
    def handler(req):
        if "oauth2" in str(req.url):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return httpx.Response(
            403,
            json={
                "error": {"code": 403, "message": "quota", "errors": [{"reason": "quotaExceeded"}]}
            },
        )

    content = ready_content(db)
    accounts(db)
    set_publisher(Platform.YOUTUBE, YouTubeClient(transport=httpx.MockTransport(handler)))
    try:
        job = jobs.create_jobs(db, content, None, targets=[PublishTarget.YOUTUBE_LONG])[0]
        db.commit()
        jobs.run_due(db, now=FUTURE)
    finally:
        set_publisher(Platform.YOUTUBE, None)
    db.refresh(job)
    assert job.status == PublishingJobStatus.RETRY_WAIT
    assert job.last_error_code == "quotaExceeded"


def test_youtube_revoked_refresh_token_needs_reconnect(db):
    def handler(req):
        if "oauth2" in str(req.url):
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(401)

    yt, _ = accounts(db)
    yt.token_expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    with pytest.raises(PublishError) as exc:
        YouTubeClient(transport=httpx.MockTransport(handler)).access_token(db, yt)
    assert exc.value.code == "reauth_required" and not exc.value.transient


# ----------------------------------------------------------------------------- Facebook client


def test_facebook_page_video_and_reel(db):
    calls: list[tuple[str, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        body = req.content.decode("latin-1")
        calls.append((url, body))
        if url.endswith("/videos") and "upload_phase" in body:
            if 'name="upload_phase"\r\n\r\nstart' in body or "upload_phase=start" in body:
                return httpx.Response(
                    200,
                    json={
                        "upload_session_id": "S1",
                        "video_id": "FB9",
                        "start_offset": "0",
                        "end_offset": "50",
                    },
                )
            if "transfer" in body:
                return httpx.Response(200, json={"start_offset": "112", "end_offset": "112"})
            return httpx.Response(200, json={"success": True})
        if url.endswith("/video_reels"):
            if "start" in body:
                return httpx.Response(200, json={"video_id": "R7", "upload_url": "x"})
            return httpx.Response(200, json={"success": True})
        if "rupload.facebook.com" in url:
            assert req.headers["authorization"].startswith("OAuth ")
            return httpx.Response(200, json={"success": True})
        if url.endswith("/thumbnails") or url.endswith("/captions"):
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404, json={"error": {"message": "nope", "code": 100}})

    content = ready_content(db)
    accounts(db)
    set_publisher(Platform.FACEBOOK, FacebookClient(transport=httpx.MockTransport(handler)))
    try:
        created = jobs.create_jobs(
            db, content, None, targets=[PublishTarget.FACEBOOK_VIDEO, PublishTarget.FACEBOOK_REEL]
        )
        db.commit()
        jobs.run_due(db, now=FUTURE)
    finally:
        set_publisher(Platform.FACEBOOK, None)
    for j in created:
        db.refresh(j)
    video, reel = created
    assert video.status == PublishingJobStatus.PROCESSING and video.external_video_id == "FB9"
    assert reel.external_video_id == "R7"
    finish = [b for u, b in calls if "finish" in b]
    assert any("published=false" in b or 'name="published"\r\n\r\nfalse' in b for b in finish)
    assert any("video_state=DRAFT" in b for b in finish)
    assert all("graph-video.facebook.com" in u for u, b in calls if u.endswith("/videos"))


def test_facebook_invalid_token_is_permanent(db):
    def handler(req):
        return httpx.Response(400, json={"error": {"message": "expired", "code": 190}})

    content = ready_content(db)
    accounts(db)
    set_publisher(Platform.FACEBOOK, FacebookClient(transport=httpx.MockTransport(handler)))
    try:
        job = jobs.create_jobs(db, content, None, targets=[PublishTarget.FACEBOOK_REEL])[0]
        db.commit()
        jobs.run_due(db, now=FUTURE)
    finally:
        set_publisher(Platform.FACEBOOK, None)
    db.refresh(job)
    assert job.status == PublishingJobStatus.FAILED and job.last_error_code == "reauth_required"


# ----------------------------------------------------------------------------- OAuth + API


def test_oauth_start_and_callback(client, db, admin, admin_headers, editor_headers, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", "cid")
    monkeypatch.setattr(s, "google_client_secret", "secret")
    assert client.get("/api/v1/oauth/youtube/start", headers=editor_headers).status_code == 403
    r = client.get("/api/v1/oauth/youtube/start", headers=admin_headers)
    assert r.status_code == 200
    q = parse_qs(urlsplit(r.json()["authorization_url"]).query)
    assert q["access_type"] == ["offline"] and "youtube.upload" in q["scope"][0]
    state = q["state"][0]

    def fake_exchange(self, db_, code, user_id):
        acct = PlatformAccount(
            platform=Platform.YOUTUBE,
            external_account_id="UC1",
            display_name="My channel",
            access_token="a",
            refresh_token="r",
        )
        db_.add(acct)
        db_.flush()
        return [acct]

    monkeypatch.setattr(YouTubeClient, "exchange_code", fake_exchange)
    bad = client.get("/api/v1/oauth/youtube/callback", params={"state": "x", "code": "c"})
    assert bad.status_code == 400
    wrong_platform = client.get(
        "/api/v1/oauth/facebook/callback", params={"state": state, "code": "c"}
    )
    assert wrong_platform.status_code == 400
    ok = client.get("/api/v1/oauth/youtube/callback", params={"state": state, "code": "c"})
    assert ok.status_code == 200 and "My channel" in ok.text
    accts = client.get("/api/v1/platform-accounts", headers=admin_headers).json()
    assert accts[0]["display_name"] == "My channel"
    assert "access_token" not in accts[0] and "refresh_token" not in accts[0]


def test_oauth_start_not_configured(client, admin_headers):
    r = client.get("/api/v1/oauth/facebook/start", headers=admin_headers)
    assert r.status_code == 409 and "META_APP_ID" in r.json()["error"]["message"]


def test_oauth_state_rejects_tampering(admin):
    st = oauth.make_state(admin.id, "youtube")
    assert oauth.read_state(st, "youtube") == admin.id
    with pytest.raises(oauth.StateError):
        oauth.read_state(st[:-2] + "xx", "youtube")


def test_sandbox_end_to_end_via_api(client, db, admin_headers, editor_headers, monkeypatch):
    import app.publishing.registry as reg

    monkeypatch.setattr(get_settings(), "publishing_mode", "sandbox")
    monkeypatch.setattr(reg, "_sandbox", None)
    content = ready_content(db, demo=True)
    r = client.post("/api/v1/platform-accounts/sandbox", headers=admin_headers)
    assert r.status_code == 200 and len(r.json()) == 2
    r = client.post(f"/api/v1/content/{content.id}/publish", json={}, headers=editor_headers)
    assert r.status_code == 201, r.text
    assert len(r.json()) == 4
    r = client.post("/api/v1/publishing/run?include_future=true", headers=admin_headers)
    assert r.json()["published"] == 4
    jobs_ = client.get("/api/v1/publishing-jobs", headers=editor_headers).json()["items"]
    assert all(j["publication_url"].startswith("sandbox://") for j in jobs_)
    detail = client.get(f"/api/v1/publishing-jobs/{jobs_[0]['id']}", headers=editor_headers)
    assert detail.json()["results"][0]["outcome"] == "success"
    # takedown goes through the same (sandbox) client
    from app.rights.takedown import get_client

    assert get_client(Platform.YOUTUBE) is reg._sandbox


def test_sandbox_accounts_refused_in_live_mode(client, admin_headers):
    r = client.post("/api/v1/platform-accounts/sandbox", headers=admin_headers)
    assert r.status_code == 409


def test_cancel_and_retry_api(client, db, editor_headers, admin_headers):
    content = ready_content(db)
    accounts(db)
    job = jobs.create_jobs(db, content, None, targets=[PublishTarget.YOUTUBE_LONG])[0]
    db.commit()
    r = client.post(f"/api/v1/publishing-jobs/{job.id}/cancel", headers=editor_headers)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert (
        client.post(f"/api/v1/publishing-jobs/{job.id}/retry", headers=editor_headers).status_code
        == 403
    )
    r = client.post(f"/api/v1/publishing-jobs/{job.id}/retry", headers=admin_headers)
    assert r.status_code == 200 and r.json()["status"] == "retry_wait"


def test_enable_public_on_account_is_admin_only(client, db, editor_headers, admin_headers):
    yt, _ = accounts(db)
    url = f"/api/v1/platform-accounts/{yt.id}"
    assert (
        client.patch(
            url, json={"public_publishing_enabled": True}, headers=editor_headers
        ).status_code
        == 403
    )
    r = client.patch(
        url, json={"public_publishing_enabled": True, "territory": "IN"}, headers=admin_headers
    )
    assert r.status_code == 200 and r.json()["public_publishing_enabled"] is True


def test_production_refuses_sandbox_mode():
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="sandbox"):
        Settings(
            environment="production",
            secret_key="x" * 40,
            token_encryption_keys="k",
            publishing_mode="sandbox",
            database_url="postgresql+psycopg://u:p@h/d",
            trusted_hosts=["a.example"],
        )
