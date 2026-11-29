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
