"""Stage 11:00: narration, rendering, subtitles and thumbnails.

For each Content in NARRATION (both scripts approved):
  rights re-check -> per scene TTS -> caption cues -> original scene frames (Pillow, captions
  burned in when BURN_IN_SUBTITLES) -> FFmpeg concat with the narration track ->
  1080x1920 SHORT and 1920x1080 LONG MP4s, SRT + VTT sidecars, thumbnails -> READY.

Only generated graphics are used. The source video is never cropped, mirrored or re-used.
"""

from __future__ import annotations

import logging
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Content, MediaAsset, Script, SourceVideo, Subtitle, Thumbnail
from app.models.enums import (
    ContentStatus,
    MediaAssetType,
    RightsCheckContext,
    SourceVideoStatus,
    VideoFormat,
)
from app.production.scripting import FORMATS, approved_script
from app.rights.engine import RightsUse, evaluate
from app.services.storage import get_storage, sha256_file
from app.video import ffmpeg, graphics, subtitles
from app.video.tts import TTSError, TTSProvider, get_tts, resolve_voice

log = logging.getLogger(__name__)

FORMAT_SIZE: dict[VideoFormat, tuple[int, int]] = {
    VideoFormat.SHORT: (1080, 1920),
    VideoFormat.LONG: (1920, 1080),
}
THUMB_SIZE: dict[VideoFormat, tuple[int, int]] = {
    VideoFormat.SHORT: (1080, 1920),
    VideoFormat.LONG: (1280, 720),
}
CAPTION_WORDS = {VideoFormat.SHORT: 8, VideoFormat.LONG: 14}
MAX_SHORT_SECONDS = 60.0
FPS = 30


class RenderError(Exception):
    pass


@dataclass
class RenderReport:
    processed: int = 0
    ready: int = 0
    blocked: int = 0
    failed: int = 0
    skipped: str | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)


def rendered_video(db: Session, content: Content, fmt: VideoFormat) -> MediaAsset | None:
    return db.scalars(
        select(MediaAsset)
        .where(
            MediaAsset.content_id == content.id,
            MediaAsset.asset_type == MediaAssetType.RENDERED_VIDEO,
            MediaAsset.format == fmt,
        )
        .order_by(MediaAsset.id.desc())
    ).first()


def _store(
    db: Session,
    content: Content,
    path: str,
    key: str,
    asset_type: MediaAssetType,
    fmt: VideoFormat,
    mime: str,
    meta: dict[str, Any],
    **extra: Any,
) -> MediaAsset:
    storage = get_storage()
    storage.put_file(key, path, mime)
    asset = MediaAsset(
        content_id=content.id,
        asset_type=asset_type,
        format=fmt,
        storage_key=key,
        mime_type=mime,
        size_bytes=os.path.getsize(path),
        sha256=sha256_file(path),
        origin="generated",
        attribution_text=content.attribution_text,
        asset_metadata=meta,
        **extra,
    )
    db.add(asset)
    db.flush()
    return asset


def _concat_audio(parts: list[tuple[str | None, float]], out: str) -> None:
    """parts: (audio file, None) or (None, seconds of silence). Writes an AAC track."""
    args: list[str] = []
    labels = []
    for i, (path, secs) in enumerate(parts):
        if path:
            args += ["-i", path]
        else:
            args += ["-f", "lavfi", "-t", f"{secs:.3f}", "-i", "anullsrc=r=44100:cl=mono"]
        labels.append(f"[{i}:a]aresample=44100,aformat=channel_layouts=mono[a{i}]")
    graph = ";".join(labels) + ";" + "".join(f"[a{i}]" for i in range(len(parts)))
    graph += f"concat=n={len(parts)}:v=0:a=1[out]"
    ffmpeg.run(
        [*args, "-filter_complex", graph, "-map", "[out]", "-c:a", "aac", "-b:a", "160k", out]
    )


def render_format(db: Session, content: Content, script: Script, tts: TTSProvider) -> MediaAsset:
    s = get_settings()
    fmt = script.format
    w, h = FORMAT_SIZE[fmt]
    demo = content.is_demo or tts.is_demo
    voice = resolve_voice(content.narration_voice)
    style = content.narration_style or s.default_narration_style
    speed = content.narration_speed or 1.0
    scenes = script.scene_plan or [
        {
            "narration": " ".join([script.hook, script.body, script.conclusion]),
            "visual": script.title,
        }
    ]
    base = f"content/{content.id}/{fmt.value}/v{script.version}-{uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory(prefix="ccipa-render-") as tmp:
        audio_parts: list[tuple[str | None, float]] = (
            [(None, s.intro_seconds)] if s.intro_seconds > 0 else []
        )
        segments: list[tuple[str, float]] = []
        cues: list[subtitles.Cue] = []
        t = s.intro_seconds
        if s.intro_seconds > 0:
            intro = os.path.join(tmp, "intro.png")
            graphics.title_card(w, h, title=script.title, subtitle=s.channel_name, demo=demo).save(
                intro
            )
            segments.append((intro, s.intro_seconds))
        for i, scene in enumerate(scenes):
            narration = str(scene.get("narration", "")).strip()
            if not narration:
                continue
            audio = os.path.join(tmp, f"scene_{i:03d}.mp3")
            tts.synthesize(narration, audio, voice=voice, style=style, speed=speed)
            dur = float(ffmpeg.probe(audio)["duration"])  # type: ignore[arg-type]
            audio_parts.append((audio, 0.0))
            chunks = subtitles.split_caption_chunks(narration, CAPTION_WORDS[fmt])
            scene_cues = subtitles.time_chunks(chunks, t, dur)
            cues += scene_cues
            for j, cue in enumerate(scene_cues):
                frame = os.path.join(tmp, f"f_{i:03d}_{j:03d}.png")
                graphics.scene_frame(
                    w,
                    h,
                    heading=script.title,
                    visual=str(scene.get("visual", "")),
                    caption=cue.text if s.burn_in_subtitles else None,
                    index=i,
                    total=len(scenes),
                    demo=demo,
                ).save(frame)
                segments.append((frame, cue.end - cue.start))
            t += dur
        if not cues:
            raise RenderError(f"{fmt.value} script has no narration")
        outro = os.path.join(tmp, "outro.png")
        graphics.title_card(
            w,
            h,
            title="Thanks for watching",
            demo=demo,
            subtitle=content.attribution_text or s.channel_name,
        ).save(outro)
        segments.append((outro, s.outro_seconds))
        audio_parts.append((None, s.outro_seconds))
        total = t + s.outro_seconds
        if fmt == VideoFormat.SHORT and total > MAX_SHORT_SECONDS:
            raise RenderError(
                f"short video would be {total:.0f}s (max {MAX_SHORT_SECONDS:.0f}s); shorten "
                "the short script or raise the narration speed"
            )

        narration_path = os.path.join(tmp, "narration.m4a")
        _concat_audio(audio_parts, narration_path)
        listing = os.path.join(tmp, "frames.txt")
        with open(listing, "w", encoding="utf-8") as fh:
            for path, dur in segments:
                fh.write(f"file '{os.path.basename(path)}'\nduration {max(dur, 0.04):.3f}\n")
            fh.write(f"file '{os.path.basename(segments[-1][0])}'\n")
        video_path = os.path.join(tmp, "video.mp4")
        ffmpeg.run(
            [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                listing,
                "-i",
                narration_path,
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-vf",
                f"scale={w}:{h}:flags=lanczos,format=yuv420p,fps={FPS}",
                "-c:v",
                "libx264",
                "-preset",
                s.render_preset,
                "-tune",
                "stillimage",
                "-crf",
                "20",
                "-c:a",
                "copy",
                "-shortest",
                "-movflags",
                "+faststart",
                video_path,
            ]
        )
        info = ffmpeg.probe(video_path)
        meta = {
            "script_id": script.id,
            "script_version": script.version,
            "demo": demo,
            "voice": voice,
            "tts": tts.name,
            "burned_in_subtitles": s.burn_in_subtitles,
        }
        _store(
            db,
            content,
            narration_path,
            f"{base}/narration.m4a",
            MediaAssetType.NARRATION_AUDIO,
            fmt,
            "audio/mp4",
            meta,
            duration_seconds=float(info["duration"]),
        )  # type: ignore[arg-type]
        video = _store(
            db,
            content,
            video_path,
            f"{base}/video.mp4",
            MediaAssetType.RENDERED_VIDEO,
            fmt,
            "video/mp4",
            meta,
            duration_seconds=float(info["duration"]),  # type: ignore[arg-type]
            width=info["width"],
            height=info["height"],
        )
        for ext, text, mime in (
            ("srt", subtitles.to_srt(cues), "application/x-subrip"),
            ("vtt", subtitles.to_vtt(cues), "text/vtt"),
        ):
            p = os.path.join(tmp, f"captions.{ext}")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)
            sub_asset = _store(
                db,
                content,
                p,
                f"{base}/captions.en.{ext}",
                MediaAssetType.SUBTITLE_FILE,
                fmt,
                mime,
                meta,
            )
            db.add(
                Subtitle(
                    content_id=content.id,
                    script_id=script.id,
                    video_asset_id=video.id,
                    language="en",
                    file_format=ext,
                    storage_key=sub_asset.storage_key,
                    is_burned_in=s.burn_in_subtitles,
                )
            )
        tw, th = THUMB_SIZE[fmt]
        thumb_path = os.path.join(tmp, "thumb.jpg")
        graphics.thumbnail(tw, th, title=script.title, demo=demo).save(
            thumb_path, "JPEG", quality=90
        )
        img = _store(
            db,
            content,
            thumb_path,
            f"{base}/thumbnail.jpg",
            MediaAssetType.THUMBNAIL_IMAGE,
            fmt,
            "image/jpeg",
            meta,
            width=tw,
            height=th,
        )
        for old in db.scalars(
            select(Thumbnail).where(Thumbnail.content_id == content.id, Thumbnail.format == fmt)
        ):
            old.is_selected = False
        db.add(
            Thumbnail(
                content_id=content.id,
                image_asset_id=img.id,
                format=fmt,
                title_text=script.title[:120],
                width=tw,
                height=th,
                is_selected=True,
            )
        )
    db.flush()
    return video


def render_content(db: Session, content: Content, tts: TTSProvider) -> None:
    video = db.get(SourceVideo, content.source_video_id)
    if video is None:  # pragma: no cover
        raise RenderError("source video missing")
    decision = evaluate(
        db, video, RightsUse(), context=RightsCheckContext.PRE_PRODUCTION, content=content
    )
    if not decision.allowed:
        content.status = ContentStatus.BLOCKED
        content.status_reason = ("rights: " + "; ".join(decision.reasons))[:2000]
        return
    content.status = ContentStatus.RENDERING
    content.is_demo = content.is_demo or tts.is_demo
    for fmt in FORMATS:
        script = approved_script(db, content, fmt)
        if script is None:
            raise RenderError(f"no approved {fmt.value} script")
        existing = rendered_video(db, content, fmt)
        if existing and existing.asset_metadata.get("script_id") == script.id:
            continue
        render_format(db, content, script, tts)
    content.status = ContentStatus.READY
    content.status_reason = None
    video.status = SourceVideoStatus.PRODUCED


def stage_render(db: Session, tts: TTSProvider | None = None) -> dict[str, Any]:
    report = RenderReport()
    tts = tts or get_tts()
    if tts is None:
        report.skipped = "TTS_PROVIDER/AI_PROVIDER is 'none': narration is switched off"
        return report.__dict__
    for content in db.scalars(
        select(Content).where(Content.status == ContentStatus.NARRATION)
    ).all():
        report.processed += 1
        try:
            render_content(db, content, tts)
        except RenderError as exc:
            db.rollback()
            content = db.get(Content, content.id)  # type: ignore[assignment]
            content.status = ContentStatus.FAILED
            content.status_reason = str(exc)[:2000]
        except (TTSError, ffmpeg.FFmpegError, OSError) as exc:
            db.rollback()
            content = db.get(Content, content.id)  # type: ignore[assignment]
            content.status = ContentStatus.NARRATION
            content.status_reason = f"retry pending: {exc}"[:2000]
            report.errors.append({"content_id": content.id, "error": str(exc)[:300]})
        if content.status == ContentStatus.READY:
            report.ready += 1
        elif content.status == ContentStatus.BLOCKED:
            report.blocked += 1
        elif content.status == ContentStatus.FAILED:
            report.failed += 1
        db.commit()
    return report.__dict__


def rerender(db: Session, content: Content) -> Content:
    """Queue a fresh render (e.g. after changing the voice)."""
    if content.status not in (ContentStatus.READY, ContentStatus.FAILED):
        raise RenderError(f"content is {content.status.value}")
    if not all(approved_script(db, content, f) for f in FORMATS):
        raise RenderError("both scripts must be approved")
    for asset in db.scalars(
        select(MediaAsset).where(
            MediaAsset.content_id == content.id,
            MediaAsset.asset_type == MediaAssetType.RENDERED_VIDEO,
        )
    ):
        asset.asset_metadata = {**asset.asset_metadata, "script_id": None, "superseded": True}
    content.status = ContentStatus.NARRATION
    content.status_reason = "re-render requested"
    db.flush()
    return content
