"""Upload validation by content (magic bytes), never by client-supplied name or MIME type."""

from __future__ import annotations

from dataclasses import dataclass


class FileValidationError(ValueError):
    pass


@dataclass(frozen=True)
class DetectedType:
    mime_type: str
    extension: str


_SIGNATURES: list[tuple[bytes, DetectedType]] = [
    (b"%PDF-", DetectedType("application/pdf", "pdf")),
    (b"\x89PNG\r\n\x1a\n", DetectedType("image/png", "png")),
    (b"\xff\xd8\xff", DetectedType("image/jpeg", "jpg")),
]

TEXT = DetectedType("text/plain", "txt")


def detect_type(data: bytes) -> DetectedType | None:
    for sig, kind in _SIGNATURES:
        if data.startswith(sig):
            return kind
    # Plain text / saved e-mail (.eml): valid UTF-8 with no NUL or control junk.
    sample = data[:65536]
    if b"\x00" in sample:
        return None
    try:
        text = sample.decode("utf-8")
    except UnicodeDecodeError:
        # The sample cut may split a multi-byte character; retry without the tail.
        try:
            text = sample[:-3].decode("utf-8")
        except UnicodeDecodeError:
            return None
    bad = sum(1 for c in text if ord(c) < 32 and c not in "\r\n\t\f")
    return TEXT if bad == 0 else None


EVIDENCE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "text/plain"})


def validate_evidence(data: bytes, max_bytes: int) -> DetectedType:
    if not data:
        raise FileValidationError("File is empty")
    if len(data) > max_bytes:
        raise FileValidationError(f"File exceeds the {max_bytes} byte limit")
    kind = detect_type(data)
    if kind is None or kind.mime_type not in EVIDENCE_TYPES:
        raise FileValidationError(
            "Unsupported file type; upload PDF, PNG, JPEG or plain text/e-mail"
        )
    return kind


def detect_media(head: bytes) -> str | None:
    """Recognise common audio/video containers from their first bytes.

    Text-based "media" (HLS/DASH playlists, ffconcat lists, SDP) is rejected on purpose:
    those formats make FFmpeg open other files or URLs.
    """
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mp4"  # MP4 / MOV / M4A / 3GP
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "matroska"  # MKV / WebM
    if head.startswith(b"RIFF") and head[8:12] in (b"WAVE", b"AVI "):
        return "riff"
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "mpeg-audio"  # MP3 / ADTS AAC
    if head.startswith(b"OggS"):
        return "ogg"
    if head.startswith(b"fLaC"):
        return "flac"
    if head.startswith(b"FLV"):
        return "flv"
    if len(head) > 188 and head[0] == 0x47 and head[188] == 0x47:
        return "mpeg-ts"
    return None
