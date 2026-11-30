from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.models import Content, MediaAsset, Script, SourceVideo, Subtitle, Thumbnail
from app.models.enums import (
    ContentStatus,
    MediaAssetType,
    ScriptStatus,
    SourceVideoStatus,
    VideoFormat,
)
from app.production import render
from app.services.storage import S3Storage
from app.video import ffmpeg, subtitles
from app.video.tts import DemoTTS, TTSError, resolve_voice
from tests.content_helpers import selected_video


@pytest.fixture(autouse=True)
def small_renders(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setitem(render.FORMAT_SIZE, VideoFormat.SHORT, (180, 320))
    monkeypatch.setitem(render.FORMAT_SIZE, VideoFormat.LONG, (320, 180))
    monkeypatch.setitem(render.THUMB_SIZE, VideoFormat.SHORT, (180, 320))
    monkeypatch.setitem(render.THUMB_SIZE, VideoFormat.LONG, (320, 180))
    s = get_settings()
    monkeypatch.setattr(s, "intro_seconds", 0.5)
    monkeypatch.setattr(s, "outro_seconds", 2.0)
    monkeypatch.setattr(s, "render_preset", "ultrafast")


def ready_for_narration(db, words: int = 12, status=ContentStatus.NARRATION) -> Content:
    video = selected_video(db)
    video.status = SourceVideoStatus.IN_PRODUCTION
    content = Content(
        source_video_id=video.id,
        title="Why is the sky blue?",
        category=video.category,
        status=status,
        attribution_text="Original by 科学实验室",
    )
    db.add(content)
    db.flush()
    text = " ".join(["Sunlight scatters in air."] * (words // 4))
    for fmt in (VideoFormat.SHORT, VideoFormat.LONG):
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
                scene_plan=[
                    {"narration": text, "visual": "Diagram of scattering"},
                    {"narration": "That is the answer.", "visual": "Summary"},
                ],
                word_count=words,
            )
        )
    db.commit()
    return content


def test_subtitle_timing_and_formats():
    chunks = subtitles.split_caption_chunks("One two three. Four five six seven eight nine.", 4)
    assert chunks[0] == "One two three." or len(chunks[0].split()) <= 4
    cues = subtitles.time_chunks(["aa", "aaaa"], 1.0, 3.0)
    assert cues[0].start == 1.0 and cues[-1].end == 4.0
    srt = subtitles.to_srt(cues)
    assert "00:00:01,000 --> 00:00:02,000" in srt
    assert subtitles.to_vtt(cues).startswith("WEBVTT")


def test_voice_resolution():
    assert resolve_voice("male") == "onyx" and resolve_voice("female") == "nova"
    assert resolve_voice("alloy") == "alloy"


def test_render_produces_videos_subtitles_thumbnails(db):
    content = ready_for_narration(db)
    report = render.stage_render(db, DemoTTS())
    assert report["ready"] == 1, report
    db.refresh(content)
    assert content.status == ContentStatus.READY and content.is_demo
    assert db.get(SourceVideo, content.source_video_id).status == SourceVideoStatus.PRODUCED
    videos = db.scalars(
        select(MediaAsset).where(MediaAsset.asset_type == MediaAssetType.RENDERED_VIDEO)
    ).all()
    assert {v.format for v in videos} == {VideoFormat.SHORT, VideoFormat.LONG}
    from app.services.storage import get_storage

    for v in videos:
        with get_storage().local_path(v.storage_key) as p:
            info = ffmpeg.probe(p)
        assert info["has_audio"] and info["has_video"]
        assert (info["width"], info["height"]) == render.FORMAT_SIZE[v.format]
        assert v.duration_seconds > 3 and v.origin == "generated"
        assert v.asset_metadata["demo"] is True
    assert len(db.scalars(select(Subtitle)).all()) == 4
    assert len(db.scalars(select(Thumbnail).where(Thumbnail.is_selected)).all()) == 2
    srt = db.scalars(select(Subtitle).where(Subtitle.file_format == "srt")).first()
    assert b"Sunlight scatters" in get_storage().get(srt.storage_key)
    # idempotent: nothing to do on the next run
    assert render.stage_render(db, DemoTTS())["processed"] == 0


def test_short_longer_than_60s_fails(db):
    content = ready_for_narration(db, words=200)
    render.stage_render(db, DemoTTS())
    db.refresh(content)
    assert content.status == ContentStatus.FAILED
    assert "max 60s" in content.status_reason


def test_render_blocked_when_licence_revoked(db):
    content = ready_for_narration(db)
    from datetime import UTC, datetime

    from app.models import Licence
    from app.models.enums import RightsStatus

    lic = db.scalars(select(Licence)).one()
    lic.status = RightsStatus.REVOKED
    lic.revoked_at = datetime.now(UTC)
    db.commit()
    render.stage_render(db, DemoTTS())
    db.refresh(content)
    assert content.status == ContentStatus.BLOCKED
    assert not db.scalars(select(MediaAsset)).all()


def test_tts_error_keeps_content_for_retry(db):
    content = ready_for_narration(db)

    class Broken(DemoTTS):
        def synthesize(self, *a, **k):
            raise TTSError("service unavailable")

    report = render.stage_render(db, Broken())
    db.refresh(content)
    assert content.status == ContentStatus.NARRATION and report["errors"]


def test_render_skipped_without_provider(db):
    from app.video.tts import set_tts

    set_tts(None)
    assert render.stage_render(db)["skipped"]


def test_rerender_and_api(client, db, editor_headers, viewer_headers, admin_headers):
    content = ready_for_narration(db)
    r = client.post("/api/v1/production/run/render", headers=admin_headers)
    # Default provider is "none" in tests: the stage is skipped rather than faking anything.
    assert r.status_code == 200 and r.json()["skipped"]
    render.stage_render(db, DemoTTS())
    r = client.get(f"/api/v1/content/{content.id}/assets", headers=viewer_headers)
    assert r.status_code == 200
    video = next(a for a in r.json() if a["asset_type"] == "rendered_video")
    r = client.get(f"/api/v1/media-assets/{video['id']}/file", headers=viewer_headers)
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    assert r.content[4:8] == b"ftyp"
    assert client.get(f"/api/v1/media-assets/{video['id']}/file").status_code == 401
    r = client.patch(
        f"/api/v1/content/{content.id}/narration",
        json={"narration_voice": "male", "narration_speed": 1.2},
        headers=editor_headers,
    )
    assert r.status_code == 200
    r = client.post(f"/api/v1/content/{content.id}/rerender", headers=editor_headers)
    assert r.status_code == 200 and r.json()["status"] == "narration"
    render.stage_render(db, DemoTTS())
    db.expire_all()
    assert db.get(Content, content.id).status == ContentStatus.READY
    vids = db.scalars(
        select(MediaAsset).where(MediaAsset.asset_type == MediaAssetType.RENDERED_VIDEO)
    ).all()
    assert len(vids) == 4 and len({v.storage_key for v in vids}) == 4


def test_s3_storage_uses_private_encrypted_objects(tmp_path):
    client = MagicMock()
    store = S3Storage("bucket", "ccipa", client=client)
    store.put("a/b.txt", b"x", "text/plain")
    kwargs = client.put_object.call_args.kwargs
    assert kwargs["Key"] == "ccipa/a/b.txt" and kwargs["ServerSideEncryption"] == "AES256"
    assert "ACL" not in kwargs

    err = Exception("nf")
    err.response = {"Error": {"Code": "404"}}
    client.head_object.side_effect = err
    assert store.exists("a/b.txt") is False

    def fake_download(bucket, key, path):
        with open(path, "wb") as fh:
            fh.write(b"data")

    client.download_file.side_effect = fake_download
    with store.local_path("a/b.txt") as p:
        assert open(p, "rb").read() == b"data"
    import os

    assert not os.path.exists(p)
    with pytest.raises(Exception):  # noqa: B017
        store.put("../escape", b"x", "text/plain")


def test_cjk_attribution_never_drawn_as_boxes(monkeypatch):
    from app.video import graphics

    graphics.cjk_font_path.cache_clear()
    monkeypatch.setattr(graphics, "CJK_FONT_CANDIDATES", ())
    try:
        out = graphics.drawable("Original by 科学实验室 https://x.cn")
        assert "科" not in out and "description" in out
        assert graphics.drawable("Plain English") == "Plain English"
    finally:
        graphics.cjk_font_path.cache_clear()
