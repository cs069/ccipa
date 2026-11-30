"""Source media acquisition: licensed partner media URL or a manual upload.

Only media the licence holder supplied is used (a media URL in the partner feed, or a file an
editor uploads). CCIPA never downloads from platforms that do not offer authorised downloads.
"""

from __future__ import annotations

import os
import tempfile

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.files import detect_media
from app.discovery.http import SafeFetcher
from app.models import MediaAsset, SourceVideo
from app.models.enums import MediaAssetType
from app.services.storage import get_storage, sha256_file
from app.video import ffmpeg

ALLOWED_MEDIA_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".mp3", ".m4a", ".wav", ".aac"}


class MediaError(Exception):
    pass


def source_media(db: Session, video: SourceVideo) -> MediaAsset | None:
    return db.scalars(
        select(MediaAsset)
        .where(
            MediaAsset.source_video_id == video.id,
            MediaAsset.asset_type == MediaAssetType.SOURCE_VIDEO,
        )
        .order_by(MediaAsset.id.desc())
    ).first()


def media_url(video: SourceVideo) -> str | None:
    raw = video.raw_metadata or {}
    feed = raw.get("feed") if isinstance(raw.get("feed"), dict) else {}
    url = feed.get("media_url") or raw.get("media_url")
    return str(url) if url else None


def store_media_file(
    db: Session, video: SourceVideo, path: str, origin: str, filename: str | None = None
) -> MediaAsset:
    """Validate a local file (container signature, then FFmpeg) and store it as the video's
    source media."""
    with open(path, "rb") as fh:
        kind = detect_media(fh.read(512))
    if kind is None:
        raise MediaError("Unsupported file: not a recognised audio/video container")
    try:
        info = ffmpeg.probe(path)
    except ffmpeg.FFmpegError as exc:
        raise MediaError(f"Not a readable audio/video file: {exc}") from exc
    if not (info["has_audio"] or info["has_video"]):
        raise MediaError("File has no audio or video stream")
    digest = sha256_file(path)
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in ALLOWED_MEDIA_EXT:
        ext = ".mp4" if info["has_video"] else ".m4a"
    key = f"source-media/{video.id}/{digest}{ext}"
    storage = get_storage()
    if not storage.exists(key):
        storage.put_file(key, path, "video/mp4" if info["has_video"] else "audio/mp4")
    existing = db.scalars(select(MediaAsset).where(MediaAsset.storage_key == key)).first()
    if existing:
        return existing
    asset = MediaAsset(
        source_video_id=video.id,
        asset_type=MediaAssetType.SOURCE_VIDEO,
        storage_key=key,
        mime_type="video/mp4" if info["has_video"] else "audio/mp4",
        size_bytes=os.path.getsize(path),
        sha256=digest,
        duration_seconds=float(info["duration"]),  # type: ignore[arg-type]
        width=info["width"],  # type: ignore[arg-type]
        height=info["height"],  # type: ignore[arg-type]
        origin="source",
        asset_metadata={"acquired_via": origin, "has_audio": info["has_audio"]},
    )
    db.add(asset)
    db.flush()
    return asset


def acquire(
    db: Session, video: SourceVideo, fetcher: SafeFetcher | None = None
) -> MediaAsset | None:
    """Return the stored source media, downloading the partner media URL if needed."""
    existing = source_media(db, video)
    if existing:
        return existing
    url = media_url(video)
    if not url:
        return None
    fetcher = fetcher or SafeFetcher()
    with tempfile.TemporaryDirectory(prefix="ccipa-media-") as tmp:
        path = os.path.join(tmp, "media.bin")
        fetcher.download_to_file(url, path, get_settings().media_max_bytes)
        return store_media_file(db, video, path, "partner_media_url", url.split("?")[0])
