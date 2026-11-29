"""Metadata fingerprint used for cross-source duplicate detection.

Two uploads of the same video (re-posts, mirrors on another feed) usually share
a title and a near-identical duration. The fingerprint normalises the title
(Unicode NFKC, case-fold, strip punctuation/whitespace and common re-post
markers). Durations are compared separately with a tolerance
(DURATION_TOLERANCE_SECONDS) because fixed buckets split near-equal values.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

_REPOST_MARKERS = re.compile(
    r"(【[^】]*】|\[[^\]]*\]|（[^）]*）|\([^)]*\)|转载|搬运|高清|4k|1080p)", re.I
)
_NON_WORD = re.compile(r"[\W_]+", re.UNICODE)


def normalise_title(title: str) -> str:
    t = unicodedata.normalize("NFKC", title).casefold()
    t = _REPOST_MARKERS.sub("", t)
    return _NON_WORD.sub("", t)


DURATION_TOLERANCE_SECONDS = 3


def content_fingerprint(title: str) -> str | None:
    norm = normalise_title(title)
    if len(norm) < 4:  # too little signal to call anything a duplicate
        return None
    return hashlib.sha256(norm.encode()).hexdigest()


def durations_match(a: int | None, b: int | None) -> bool:
    """Unknown durations match (title alone decides); known ones must be within tolerance."""
    if a is None or b is None:
        return True
    return abs(a - b) <= DURATION_TOLERANCE_SECONDS
