"""Phase 9: security hardening and coverage of the provider/OAuth code paths (all mocked)."""

from __future__ import annotations

import json
import logging
import os

import httpx
import pytest
from openai import OpenAI
from sqlalchemy import text

from app.ai.content import ContentAIError, OpenAIContentAI, ScriptBrief
from app.core.config import get_settings
from app.core.files import detect_media
from app.core.logging import JsonFormatter, redact
from app.models import PlatformAccount
from app.models.enums import FactCheckVerdict, Platform, VideoFormat
from app.publishing.facebook import FacebookClient
from app.publishing.youtube import YouTubeClient
from app.video import ffmpeg
from tests.content_helpers import make_media_file

# ----------------------------------------------------------------------------- uploads / ffmpeg


def test_detect_media_signatures(tmp_path):
    path = make_media_file(str(tmp_path / "a.mp4"))
    with open(path, "rb") as fh:
        assert detect_media(fh.read(512)) == "mp4"
    assert detect_media(b"\x1a\x45\xdf\xa3" + b"\0" * 20) == "matroska"
    assert detect_media(b"ID3\x04" + b"\0" * 20) == "mpeg-audio"
    assert detect_media(b"RIFF\0\0\0\0WAVEfmt ") == "riff"
    assert detect_media(b"#EXTM3U\n#EXT-X-VERSION:3\nhttp://169.254.169.254/latest\n") is None
    assert detect_media(b"ffconcat version 1.0\nfile '/etc/passwd'\n") is None


def test_playlist_upload_rejected_before_ffmpeg(client, db, editor_headers):
    from tests.content_helpers import selected_video

    video = selected_video(db)
    playlist = b"#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:9/secret.ts\n"
    r = client.post(
        f"/api/v1/source-videos/{video.id}/media",
        headers=editor_headers,
        files={"file": ("x.mp4", playlist, "video/mp4")},
    )
    assert r.status_code == 422 and "container" in r.json()["error"]["message"]


def test_ffmpeg_refuses_network_inputs(tmp_path):
    # Even if a playlist reached FFmpeg, it may only open local files.
    p = tmp_path / "list.m3u8"
    p.write_text("#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:9/x.ts\n#EXT-X-ENDLIST\n")
    with pytest.raises(ffmpeg.FFmpegError):
        ffmpeg.probe(str(p))


def test_oversized_media_upload_rejected(client, db, editor_headers, monkeypatch):
    from tests.content_helpers import selected_video

    monkeypatch.setattr(get_settings(), "media_max_bytes", 1024 * 1024)
    video = selected_video(db)
    data = b"\0\0\0\x18ftypmp42" + b"0" * (1024 * 1024 + 10)
    r = client.post(
        f"/api/v1/source-videos/{video.id}/media",
        headers=editor_headers,
        files={"file": ("big.mp4", data, "video/mp4")},
    )
    assert r.status_code == 413


def test_general_body_limit_still_applies_elsewhere(client, editor_headers):
    big = b"x" * (11 * 1024 * 1024)
    r = client.post(
        "/api/v1/creators",
        headers={**editor_headers, "Content-Type": "application/json"},
        content=big,
    )
    assert r.status_code == 413


# ----------------------------------------------------------------------------- logging


def test_redaction_of_tokens_in_logs():
    msg = (
        "HTTP Request: GET https://graph.facebook.com/v21.0/me/accounts?access_token=EAAsecret"
        "&fields=id refresh_token=1//abc client_secret=xyz Authorization: Bearer ya29.tok"
    )
    out = redact(msg)
    for secret in ("EAAsecret", "1//abc", "xyz", "ya29.tok"):
        assert secret not in out
    record = logging.LogRecord("t", logging.INFO, __file__, 1, msg, None, None)
    record.extra_fields = {"password": "p", "ok": 1}
    payload = json.loads(JsonFormatter().format(record))
    assert "EAAsecret" not in payload["msg"] and payload["password"] == "***"


def test_http_client_loggers_quiet():
    from app.core.logging import configure_logging

    configure_logging("DEBUG")
    assert logging.getLogger("httpx").level >= logging.WARNING
    configure_logging("INFO")


def test_tokens_never_exposed_and_encrypted_at_rest(client, db, admin_headers):
    acct = PlatformAccount(
        platform=Platform.YOUTUBE,
        external_account_id="UCx",
        display_name="x",
        access_token="plain-access",
        refresh_token="plain-refresh",
    )
    db.add(acct)
    db.commit()
    raw = db.execute(text("SELECT access_token FROM platform_accounts")).scalar_one()
    assert "plain-access" not in raw
    body = client.get("/api/v1/platform-accounts", headers=admin_headers).text
    assert "plain-access" not in body and "plain-refresh" not in body


# ----------------------------------------------------------------------------- OpenAI content AI


def _openai_with(handler, monkeypatch) -> OpenAIContentAI:
    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", "sk-test")
    monkeypatch.setattr(s, "openai_model", "test-model")
    ai = OpenAIContentAI()
    ai.client = OpenAI(
        api_key="sk-test",
        base_url="https://api.test/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    return ai


def _chat(content: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "c",
            "object": "chat.completion",
            "created": 0,
            "model": "test-model",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(content)},
                }
            ],
        },
    )


def test_openai_content_ai_round_trip(monkeypatch, tmp_path):
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "天空是蓝色的"})
        body = json.loads(req.content)
        seen.append(body)
        if path.endswith("/responses"):
            assert body["tools"] == [{"type": "web_search"}]
            out = {
                "verdicts": [
                    {
                        "claim": "c1",
                        "verdict": "supported",
                        "confidence": 0.9,
                        "explanation": "ok",
                        "references": [
                            {
                                "title": "NASA",
                                "url": "https://nasa.gov/x",
                                "publisher": "NASA",
                                "kind": "institution",
                            }
                        ],
                    }
                ]
            }
            return httpx.Response(
                200,
                json={
                    "id": "r",
                    "object": "response",
                    "created_at": 0,
                    "model": "test-model",
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "id": "m",
                            "status": "completed",
                            "role": "assistant",
                            "content": [
                                {"type": "output_text", "text": json.dumps(out), "annotations": []}
                            ],
                        }
                    ],
                    "parallel_tool_calls": True,
                    "tool_choice": "auto",
                    "tools": [],
                },
            )
        name = body["response_format"]["json_schema"]["name"]
        assert body["response_format"]["json_schema"]["strict"] is True
        if name == "understanding":
            return _chat(
                {
                    "translation_en": "The sky is blue",
                    "topic": "Sky colour",
                    "key_facts": [{"claim": "Air scatters blue light", "importance": "high"}],
                    "questionable": ["The sky reflects the sea"],
                }
            )
        if name == "script":
            return _chat(
                {
                    "title": "Why the sky is blue",
                    "hook": "Look up.",
                    "body": "Because.",
                    "conclusion": "So.",
                    "scenes": [
                        {"narration": "Look up.", "visual": "sky"},
                        {"narration": "Because.", "visual": "air"},
                    ],
                    "description": "Explainer.",
                    "tags": ["Science"],
                }
            )
        if name == "claims":
            return _chat({"claims": ["c1"]})
        return httpx.Response(400)

    ai = _openai_with(handler, monkeypatch)
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"ID3fake")
    assert ai.transcribe(str(audio), "zh") == "天空是蓝色的"
    u = ai.understand("标题", "描述", "转录", "zh")
    assert u.topic == "Sky colour" and u.questionable == ["The sky reflects the sea"]
    d = ai.write_script(ScriptBrief(VideoFormat.SHORT, "sky", "Why", ["f"], [], "Credit", 120))
    assert d.tags == ["science"] and len(d.scenes) == 2
    assert ai.extract_claims("text") == ["c1"]
    v = ai.fact_check(["c1"], "sky")
    assert v[0].verdict == FactCheckVerdict.SUPPORTED and v[0].references[0]["url"]
    monkeypatch.setattr(get_settings(), "openai_fact_check_web_search", False)


def test_openai_invalid_output_raises(monkeypatch):
    ai = _openai_with(lambda req: _chat({"unexpected": True}), monkeypatch)
    with pytest.raises(ContentAIError, match="invalid output"):
        ai.extract_claims("text")
    ai = _openai_with(
        lambda req: httpx.Response(500, json={"error": {"message": "x"}}), monkeypatch
    )
    with pytest.raises(ContentAIError, match="request failed"):
        ai.understand("t", None, None, "zh")


def test_openai_requires_key(monkeypatch):
    monkeypatch.setattr(get_settings(), "openai_api_key", None)
    with pytest.raises(ContentAIError):
        OpenAIContentAI()


def test_openai_tts(monkeypatch, tmp_path):
    from app.video.tts import OpenAITTS

    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test")
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, content=b"ID3audio", headers={"content-type": "audio/mpeg"})

    tts = OpenAITTS()
    tts.client = OpenAI(
        api_key="sk",
        base_url="https://api.test/v1",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    out = tmp_path / "n.mp3"
    tts.synthesize("Hello", str(out), voice="nova", style="calm narrator", speed=1.1)
    assert out.read_bytes() == b"ID3audio"
    assert seen["voice"] == "nova" and seen["speed"] == 1.1 and "calm" in seen["instructions"]


# ----------------------------------------------------------------------------- OAuth exchanges


def test_youtube_exchange_code_creates_channel(db, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", "cid")
    monkeypatch.setattr(s, "google_client_secret", "sec")

    def handler(req):
        if "oauth2.googleapis.com" in str(req.url):
            assert b"grant_type=authorization_code" in req.content
            return httpx.Response(
                200,
                json={
                    "access_token": "at",
                    "refresh_token": "rt",
                    "expires_in": 3600,
                    "scope": "a b",
                },
            )
        assert req.headers["authorization"] == "Bearer at"
        return httpx.Response(200, json={"items": [{"id": "UC1", "snippet": {"title": "Chan"}}]})

    accts = YouTubeClient(httpx.MockTransport(handler)).exchange_code(db, "code", None)
    db.commit()
    assert accts[0].display_name == "Chan" and accts[0].refresh_token == "rt"
    assert accts[0].scopes == ["a", "b"]


def test_youtube_exchange_without_channel_fails(db, monkeypatch):
    def handler(req):
        if "oauth2" in str(req.url):
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3600})
        return httpx.Response(200, json={"items": []})

    from app.publishing.base import PublishError

    with pytest.raises(PublishError, match="no YouTube channel"):
        YouTubeClient(httpx.MockTransport(handler)).exchange_code(db, "code", None)


def test_facebook_exchange_code_stores_pages(db, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "meta_app_id", "app")
    monkeypatch.setattr(s, "meta_app_secret", "sec")

    def handler(req):
        url = str(req.url)
        if "oauth/access_token" in url and "fb_exchange_token" in url:
            return httpx.Response(200, json={"access_token": "long"})
        if "oauth/access_token" in url:
            return httpx.Response(200, json={"access_token": "short"})
        if "me/accounts" in url:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "P1",
                            "name": "Page one",
                            "access_token": "pt1",
                            "tasks": ["CREATE_CONTENT"],
                        },
                        {
                            "id": "P2",
                            "name": "Read only",
                            "access_token": "pt2",
                            "tasks": ["ANALYZE"],
                        },
                    ]
                },
            )
        return httpx.Response(404)

    accts = FacebookClient(httpx.MockTransport(handler)).exchange_code(db, "code", None)
    db.commit()
    assert [a.external_account_id for a in accts] == ["P1"]
    assert accts[0].access_token == "pt1" and accts[0].token_expires_at is None


def test_authorization_urls(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from app.publishing import facebook, youtube

    s = get_settings()
    for k, v in (
        ("google_client_id", "cid"),
        ("google_client_secret", "x"),
        ("meta_app_id", "app"),
        ("meta_app_secret", "y"),
    ):
        monkeypatch.setattr(s, k, v)
    yq = parse_qs(urlsplit(youtube.authorization_url("st")).query)
    assert yq["redirect_uri"] == [f"{s.public_base_url}/api/v1/oauth/youtube/callback"]
    assert yq["prompt"] == ["consent"]
    fq = parse_qs(urlsplit(facebook.authorization_url("st")).query)
    assert "pages_manage_posts" in fq["scope"][0] and fq["state"] == ["st"]


# ----------------------------------------------------------------------------- Celery tasks


def test_celery_tasks_run_stages_directly(db):
    from app.tasks import analytics, production, publishing, rights

    assert production.prepare_task()["skipped"]  # AI provider "none" in tests
    assert production.fact_check_task()["skipped"]
    assert production.render_task()["skipped"]
    assert publishing.run_due_task()["due"] == 0
    assert publishing.recover_stuck_task() == {"recovered": 0}
    assert len(analytics.collect_task()) == 3
    assert rights.expire_licences_task() is not None
    assert rights.retry_takedowns_task() is not None


def test_settings_guards_cover_new_modes():
    from pydantic import ValidationError

    from app.core.config import Settings

    base = dict(
        environment="production",
        secret_key="x" * 40,
        token_encryption_keys="k",
        database_url="postgresql+psycopg://u:p@h/d",
        trusted_hosts=["a.example"],
    )
    for bad in ({"tts_provider": "demo"}, {"storage_backend": "s3"}, {"ai_provider": "demo"}):
        with pytest.raises(ValidationError):
            Settings(**base, **bad)
    with pytest.raises(ValidationError, match="publish slot"):
        Settings(publish_slots="25:00")
    assert Settings(publish_slots="19:00,13:00").publish_slots == ["13:00", "19:00"]


def test_no_debug_files_or_secrets_committed():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for name in (".env", "backend/.env"):
        tracked = os.popen(f"git -C {root} ls-files {name}").read().strip()  # noqa: S605
        assert tracked == "", f"{name} must not be committed"
