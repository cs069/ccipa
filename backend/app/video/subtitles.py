"""Caption timing and SRT / WebVTT writers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Cue:
    start: float
    end: float
    text: str


def split_caption_chunks(text: str, max_words: int) -> list[str]:
    """Split narration into caption-sized chunks, preferring sentence boundaries."""
    words = text.split()
    chunks: list[str] = []
    current: list[str] = []
    for word in words:
        current.append(word)
        if len(current) >= max_words or (
            len(current) >= max_words // 2 and word.endswith((".", "!", "?"))
        ):
            chunks.append(" ".join(current))
            current = []
    if current:
        chunks.append(" ".join(current))
    return chunks


def time_chunks(chunks: list[str], start: float, duration: float) -> list[Cue]:
    """Spread a scene's duration over its chunks in proportion to their length."""
    weights = [max(1, len(c)) for c in chunks]
    total = sum(weights) or 1
    cues: list[Cue] = []
    t = start
    for chunk, weight in zip(chunks, weights, strict=True):
        d = duration * weight / total
        cues.append(Cue(round(t, 3), round(t + d, 3), chunk))
        t += d
    return cues


def _ts(seconds: float, sep: str) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def to_srt(cues: list[Cue]) -> str:
    return "\n".join(
        f"{i}\n{_ts(c.start, ',')} --> {_ts(c.end, ',')}\n{c.text}\n" for i, c in enumerate(cues, 1)
    )


def to_vtt(cues: list[Cue]) -> str:
    body = "\n".join(f"{_ts(c.start, '.')} --> {_ts(c.end, '.')}\n{c.text}\n" for c in cues)
    return "WEBVTT\n\n" + body
