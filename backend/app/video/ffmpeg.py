"""FFmpeg access. Uses FFMPEG_PATH, else the binary bundled with imageio-ffmpeg (works on
Windows, macOS and Linux without a separate install), else `ffmpeg` on PATH."""

from __future__ import annotations

import re
import shutil
import subprocess
from functools import lru_cache

from app.core.config import get_settings


class FFmpegError(RuntimeError):
    pass


@lru_cache
def ffmpeg_exe() -> str:
    configured = get_settings().ffmpeg_path
    if configured:
        return configured
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # package missing or unsupported platform
        found = shutil.which("ffmpeg")
        if not found:
            raise FFmpegError("FFmpeg not found: install it or set FFMPEG_PATH") from None
        return found


def run(args: list[str], timeout: float = 3600) -> subprocess.CompletedProcess[str]:
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"FFmpeg timed out after {timeout}s") from exc
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-8:])
        raise FFmpegError(f"FFmpeg failed ({proc.returncode}): {tail}")
    return proc


_DURATION = re.compile(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)")
_STREAM = re.compile(r"Stream #\d+:\d+.*?: (Video|Audio):")


# Untrusted inputs may only be read as plain local files: no network protocols, no playlists
# pointing elsewhere (prevents SSRF / local file disclosure through crafted media).
SAFE_INPUT = ["-protocol_whitelist", "file"]


def probe(path: str) -> dict[str, object]:
    """Duration (seconds) and which stream kinds a media file has, via `ffmpeg -i`."""
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-nostdin", *SAFE_INPUT, "-i", path],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    m = _DURATION.search(proc.stderr)
    if not m:
        raise FFmpegError("Not a readable audio/video file")
    h, mnt, sec = m.groups()
    kinds = set(_STREAM.findall(proc.stderr))
    dims = re.search(r"Video:.*?, (\d{2,5})x(\d{2,5})", proc.stderr)
    return {
        "duration": int(h) * 3600 + int(mnt) * 60 + float(sec),
        "has_audio": "Audio" in kinds,
        "has_video": "Video" in kinds,
        "width": int(dims.group(1)) if dims else None,
        "height": int(dims.group(2)) if dims else None,
    }


def extract_audio_chunks(src: str, out_dir: str, chunk_seconds: int = 600) -> list[str]:
    """Mono 16 kHz 48 kbps MP3 chunks (each well under the 25 MB transcription upload limit)."""
    pattern = f"{out_dir}/chunk_%03d.mp3"
    run(
        [
            *SAFE_INPUT,
            "-i",
            src,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "48k",
            "-f",
            "segment",
            "-segment_time",
            str(chunk_seconds),
            "-reset_timestamps",
            "1",
            pattern,
        ]
    )
    import glob

    return sorted(glob.glob(f"{out_dir}/chunk_*.mp3"))
