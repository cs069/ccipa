"""Source connectors: turn an authorised feed into a list of FeedItems.

* RSS / Atom feeds (``rss`` sources, and ``creator_api`` / ``partner_feed`` with format=rss)
* JSON APIs (``creator_api`` / ``partner_feed`` with format=json), mapped with
  ``items_path`` and ``field_map`` from the source config.

Credentials are read from the environment variable the source config names; they are never
stored in the database or logged.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

import feedparser

from app.core.urls import UnsafeUrlError, validate_public_http_url
from app.discovery.http import FetchError, FetchResult, SafeFetcher
from app.models import Source
from app.models.enums import SourceType

MAX_TITLE = 1000
MAX_DESCRIPTION = 20000


@dataclass
class FeedItem:
    external_id: str
    url: str
    title: str
    description: str | None = None
    published_at: datetime | None = None
    duration_seconds: int | None = None
    thumbnail_url: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParseOutcome:
    items: list[FeedItem]
    skipped: list[str] = field(default_factory=list)  # human-readable reasons


@dataclass
class ConnectorResult:
    fetch: FetchResult
    outcome: ParseOutcome | None  # None when the feed was not modified


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(value: str | None) -> str | None:
    if not value:
        return None
    parser = _TextExtractor()
    parser.feed(value)
    text = re.sub(r"\s+", " ", "".join(parser.parts)).strip()
    return text[:MAX_DESCRIPTION] or None


def parse_duration(value: Any) -> int | None:
    """Accept seconds (int/str) or [HH:]MM:SS."""
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        seconds = int(value)
    else:
        text = str(value).strip()
        if text.isdigit():
            seconds = int(text)
        elif re.fullmatch(r"\d{1,3}(:\d{1,2}){1,2}", text):
            seconds = 0
            for part in text.split(":"):
                seconds = seconds * 60 + int(part)
        else:
            return None
    return seconds if 0 < seconds <= 6 * 3600 else None


def parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        ts = value / 1000 if value > 10**11 else value  # milliseconds or seconds
        try:
            return datetime.fromtimestamp(ts, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if text.isdigit():
        return parse_datetime(int(text))
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _safe_url(value: Any) -> str | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return validate_public_http_url(value)
    except UnsafeUrlError:
        return None


def _make_item(raw: dict[str, Any], skipped: list[str]) -> FeedItem | None:
    url = _safe_url(raw.get("url"))
    title = (raw.get("title") or "").strip() if isinstance(raw.get("title"), str) else ""
    external_id = str(raw.get("external_id") or url or "").strip()[:255]
    if not url:
        skipped.append(f"item {external_id or '?'}: missing or unsafe URL")
        return None
    if not title:
        skipped.append(f"item {external_id}: missing title")
        return None
    return FeedItem(
        external_id=external_id,
        url=url,
        title=title[:MAX_TITLE],
        description=html_to_text(raw.get("description")),
        published_at=parse_datetime(raw.get("published_at")),
        duration_seconds=parse_duration(raw.get("duration_seconds")),
        thumbnail_url=_safe_url(raw.get("thumbnail_url")),
        extra=raw.get("extra") or {},
    )


def parse_rss(body: bytes, max_items: int) -> ParseOutcome:
    parsed = feedparser.parse(body)
    if parsed.bozo and not parsed.entries:
        raise FetchError(
            f"Feed could not be parsed: {parsed.get('bozo_exception')}", permanent=False
        )
    items: list[FeedItem] = []
    skipped: list[str] = []
    for entry in parsed.entries[:max_items]:
        published = None
        stamp = entry.get("published_parsed") or entry.get("updated_parsed")
        if stamp:
            published = datetime(*stamp[:6], tzinfo=UTC)
        duration = entry.get("itunes_duration")
        if duration is None and entry.get("media_content"):
            duration = entry["media_content"][0].get("duration")
        thumb = None
        if entry.get("media_thumbnail"):
            thumb = entry["media_thumbnail"][0].get("url")
        media_url = None
        for enc in entry.get("enclosures") or []:
            if str(enc.get("type", "")).startswith(("video/", "audio/")):
                media_url = enc.get("href")
                break
        if media_url is None:
            # Only real audio/video files. YouTube channel feeds list the watch-page player
            # (application/x-shockwave-flash) here, which must never be downloaded.
            for mc in entry.get("media_content") or []:
                if str(mc.get("type", "")).startswith(("video/", "audio/")):
                    media_url = mc.get("url")
                    break
        raw = {
            "external_id": entry.get("id") or entry.get("guid") or entry.get("link"),
            "url": entry.get("link"),
            "title": entry.get("title"),
            "description": entry.get("summary") or entry.get("description"),
            "published_at": published.isoformat() if published else None,
            "duration_seconds": duration,
            "thumbnail_url": thumb,
        }
        if _safe_url(media_url):
            raw["extra"] = {"media_url": media_url}
        item = _make_item(raw, skipped)
        if item:
            items.append(item)
    return ParseOutcome(items=items, skipped=skipped)


DEFAULT_FIELDS = {
    "external_id": "id",
    "url": "url",
    "title": "title",
    "description": "description",
    "published_at": "published_at",
    "duration_seconds": "duration",
    "thumbnail_url": "thumbnail",
    "creator_id": "creator_id",
    "media_url": "media_url",
}


def _walk(data: Any, path: str | None) -> Any:
    if not path:
        return data
    for key in path.split("."):
        if not isinstance(data, dict) or key not in data:
            raise FetchError(f"items_path {path!r} not found in response", permanent=True)
        data = data[key]
    return data


def parse_json(body: bytes, config: dict[str, Any]) -> ParseOutcome:
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise FetchError("Response is not valid JSON", permanent=False) from exc
    items_raw = _walk(data, config.get("items_path"))
    if not isinstance(items_raw, list):
        raise FetchError("JSON items are not a list", permanent=True)
    fields = {**DEFAULT_FIELDS, **(config.get("field_map") or {})}
    items: list[FeedItem] = []
    skipped: list[str] = []
    for obj in items_raw[: int(config.get("max_items", 50))]:
        if not isinstance(obj, dict):
            skipped.append("non-object item")
            continue
        raw = {ours: obj.get(theirs) for ours, theirs in fields.items()}
        partner_creator = raw.pop("creator_id", None)
        media_url = raw.pop("media_url", None)
        extra: dict[str, Any] = {}
        if partner_creator is not None:
            extra["partner_creator_ref"] = str(partner_creator)[:200]
        if _safe_url(media_url):
            extra["media_url"] = media_url
        if extra:
            raw["extra"] = extra
        item = _make_item(raw, skipped)
        if item:
            items.append(item)
    return ParseOutcome(items=items, skipped=skipped)


def auth_headers(config: dict[str, Any]) -> dict[str, str]:
    mode = config.get("auth", "none")
    if mode == "none":
        return {}
    var = config.get("credentials_env_var")
    secret = os.environ.get(var or "")
    if not secret:
        raise FetchError(
            f"Credentials environment variable {var} is not set on the server", permanent=True
        )
    if mode == "bearer":
        return {"Authorization": f"Bearer {secret}"}
    return {str(config["auth_header"]): secret}


def fetch_source(source: Source, fetcher: SafeFetcher) -> ConnectorResult:
    if source.source_type == SourceType.MANUAL:
        raise FetchError("Manual sources are not scanned", permanent=True)
    config = source.config or {}
    fmt = "rss" if source.source_type == SourceType.RSS else config.get("format", "json")
    headers = auth_headers(config) if source.source_type != SourceType.RSS else {}
    headers["Accept"] = (
        "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.1"
        if fmt == "rss"
        else "application/json"
    )
    result = fetcher.get(
        source.url, headers=headers, etag=source.http_etag, last_modified=source.http_last_modified
    )
    if result.not_modified:
        return ConnectorResult(fetch=result, outcome=None)
    max_items = int(config.get("max_items", 50))
    outcome = parse_rss(result.body, max_items) if fmt == "rss" else parse_json(result.body, config)
    return ConnectorResult(fetch=result, outcome=outcome)
