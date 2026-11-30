from __future__ import annotations

import httpx
import pytest

from app.discovery.connectors import parse_datetime, parse_duration, parse_json, parse_rss
from app.discovery.http import FetchError, SafeFetcher
from tests.discovery_helpers import fetcher_for, rss


def test_rss_parsing_chinese_feed() -> None:
    body = rss(
        [
            {
                "id": "BV1",
                "title": "为什么天空是蓝色的",
                "desc": "瑞利<b>散射</b>",
                "duration": "05:12",
            }
        ]
    )
    out = parse_rss(body, 50)
    assert len(out.items) == 1
    item = out.items[0]
    assert item.external_id == "BV1" and item.title == "为什么天空是蓝色的"
    assert item.description == "瑞利散射"  # HTML stripped
    assert item.duration_seconds == 312
    assert item.published_at is not None and item.published_at.tzinfo is not None


def test_rss_skips_items_with_unsafe_links() -> None:
    body = rss(
        [
            {"id": "ok", "title": "好视频"},
            {"id": "bad", "title": "坏链接", "link": "http://127.0.0.1/admin"},
        ]
    )
    out = parse_rss(body, 50)
    assert [i.external_id for i in out.items] == ["ok"]
    assert out.skipped and "unsafe" in out.skipped[0]


def test_rss_max_items() -> None:
    body = rss([{"id": str(i), "title": f"视频 {i}"} for i in range(10)])
    assert len(parse_rss(body, 3).items) == 3


def test_json_feed_with_items_path_and_field_map() -> None:
    body = b"""{"data": {"videos": [
        {"vid": "A1", "name": "\\u9ed1\\u6d1e\\u5185\\u90e8", "link": "https://api.example.cn/v/A1",
         "pub": 1764316800, "len": 600, "author": "lab-1"},
        {"vid": "A2", "name": "", "link": "https://api.example.cn/v/A2"}
    ]}}"""
    out = parse_json(
        body,
        {
            "items_path": "data.videos",
            "max_items": 50,
            "field_map": {
                "external_id": "vid",
                "title": "name",
                "url": "link",
                "published_at": "pub",
                "duration_seconds": "len",
                "creator_id": "author",
            },
        },
    )
    assert len(out.items) == 1 and out.items[0].title == "黑洞内部"
    assert out.items[0].duration_seconds == 600
    assert out.items[0].extra == {"partner_creator_ref": "lab-1"}
    assert "missing title" in out.skipped[0]


def test_json_feed_bad_path() -> None:
    with pytest.raises(FetchError):
        parse_json(b'{"items": []}', {"items_path": "data.videos"})


@pytest.mark.parametrize(
    "value, expected",
    [
        ("312", 312),
        (312, 312),
        ("1:02:03", 3723),
        ("05:12", 312),
        ("abc", None),
        (0, None),
        ("99:99:99:99", None),
    ],
)
def test_parse_duration(value, expected) -> None:
    assert parse_duration(value) == expected


def test_parse_datetime_variants() -> None:
    assert parse_datetime("2026-11-28T08:00:00Z").tzinfo is not None
    assert parse_datetime(1764316800).year == 2025
    assert parse_datetime(1764316800000).year == 2025  # milliseconds
    assert parse_datetime("not a date") is None


def test_fetch_blocks_hosts_resolving_to_private_addresses() -> None:
    called = []
    fetcher = SafeFetcher(
        transport=httpx.MockTransport(lambda r: called.append(r)),
        resolver=lambda h, p: ["10.0.0.7"],
    )
    with pytest.raises(FetchError) as err:
        fetcher.get("https://evil.example.com/feed")
    assert err.value.permanent and not called


def test_fetch_rechecks_redirect_targets() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})

    with pytest.raises(FetchError, match="Refusing"):
        fetcher_for(handler).get("https://feeds.example.cn/a.xml")


def test_fetch_follows_safe_redirect_and_returns_validators() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return httpx.Response(200, content=b"<rss/>", headers={"etag": '"v1"'})

    res = fetcher_for(handler).get("https://feeds.example.cn/old")
    assert res.url.endswith("/new") and res.etag == '"v1"'


def test_conditional_get_sends_validators() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.headers)
        return httpx.Response(304)

    res = fetcher_for(handler).get(
        "https://feeds.example.cn/a.xml", etag='"v1"', last_modified="Sat, 28 Nov 2026 00:00:00 GMT"
    )
    assert res.not_modified
    assert seen["if-none-match"] == '"v1"' and "if-modified-since" in seen


def test_response_size_cap(monkeypatch) -> None:
    fetcher = fetcher_for(lambda r: httpx.Response(200, content=b"x" * 5000))
    fetcher.max_bytes = 1000
    with pytest.raises(FetchError, match="larger"):
        fetcher.get("https://feeds.example.cn/a.xml")


def test_too_many_redirects() -> None:
    fetcher = fetcher_for(lambda r: httpx.Response(302, headers={"location": "/loop"}))
    with pytest.raises(FetchError, match="redirects"):
        fetcher.get("https://feeds.example.cn/loop")


@pytest.mark.parametrize(
    "status, permanent", [(403, True), (404, True), (429, False), (503, False)]
)
def test_http_errors_classified(status, permanent) -> None:
    with pytest.raises(FetchError) as err:
        fetcher_for(lambda r: httpx.Response(status)).get("https://feeds.example.cn/a.xml")
    assert err.value.permanent is permanent and err.value.status == status


def test_timeouts_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(FetchError, match="Timed out"):
        fetcher_for(handler).get("https://feeds.example.cn/a.xml")


YOUTUBE_CHANNEL_FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom">
 <title>Example channel</title>
 <entry>
  <id>yt:video:abc123XYZ00</id>
  <yt:videoId>abc123XYZ00</yt:videoId>
  <title>Why is the sky blue?</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v=abc123XYZ00"/>
  <published>2026-11-01T08:00:00+00:00</published>
  <media:group>
   <media:title>Why is the sky blue?</media:title>
   <media:content url="https://www.youtube.com/v/abc123XYZ00?version=3" type="application/x-shockwave-flash" width="640" height="390"/>
   <media:thumbnail url="https://i.ytimg.com/vi/abc123XYZ00/hqdefault.jpg" width="480" height="360"/>
   <media:description>Rayleigh scattering explained.</media:description>
  </media:group>
 </entry>
</feed>"""


def test_youtube_channel_feed_parses_without_a_media_url() -> None:
    """The watch-page player in YouTube feeds is not a media file and must not be fetched."""
    outcome = parse_rss(YOUTUBE_CHANNEL_FEED, 50)
    assert len(outcome.items) == 1
    item = outcome.items[0]
    assert item.external_id == "yt:video:abc123XYZ00"
    assert item.url == "https://www.youtube.com/watch?v=abc123XYZ00"
    assert item.title == "Why is the sky blue?"
    assert item.thumbnail_url == "https://i.ytimg.com/vi/abc123XYZ00/hqdefault.jpg"
    assert "media_url" not in item.extra


def test_rss_media_content_video_file_is_kept() -> None:
    body = b"""<?xml version="1.0"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>
    <title>Partner</title><item><guid>v1</guid><title>Clip</title><link>https://partner.example.com/v1</link>
    <media:content url="https://cdn.partner.example.com/v1.mp4" type="video/mp4" duration="120"/>
    </item></channel></rss>"""
    item = parse_rss(body, 10).items[0]
    assert item.extra["media_url"] == "https://cdn.partner.example.com/v1.mp4"
    assert item.duration_seconds == 120
