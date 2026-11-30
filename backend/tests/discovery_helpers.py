"""Shared fakes for discovery tests: no network, no AI calls."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.orm import Session

from app.ai.provider import AIError, VideoAnalysis
from app.discovery.http import SafeFetcher
from app.models import Creator, Licence, Source
from app.models.enums import ContentCategory, RightsStatus, SourceType

PUBLIC_IP = "93.184.216.34"


def public_resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


def fetcher_for(handler: Callable[[httpx.Request], httpx.Response]) -> SafeFetcher:
    return SafeFetcher(transport=httpx.MockTransport(handler), resolver=public_resolver)


def rss(items: list[dict]) -> bytes:
    entries = []
    for it in items:
        entries.append(f"""
    <item>
      <title>{it["title"]}</title>
      <link>{it.get("link", "https://www.example.cn/v/" + it["id"])}</link>
      <guid>{it["id"]}</guid>
      <description><![CDATA[<p>{it.get("desc", "")}</p>]]></description>
      <pubDate>{it.get("date", "Sat, 28 Nov 2026 08:00:00 +0800")}</pubDate>
      <itunes:duration>{it.get("duration", "05:12")}</itunes:duration>
    </item>""")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel><title>科学实验室</title><link>https://www.example.cn/</link>
  {"".join(entries)}
  </channel></rss>""".encode()


class FakeAnalysis:
    """Deterministic stand-in for the AI provider, keyed on words in the Chinese title."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail_on: set[str] = set()

    def analyse_video(self, title: str, description: str | None, language: str) -> VideoAnalysis:
        self.calls.append(title)
        if any(w in title for w in self.fail_on):
            raise AIError("simulated provider outage")
        table = {
            "天空": ("Why is the sky blue?", ContentCategory.EVERYDAY_PHENOMENA, 0.9, []),
            "黑洞": ("What happens inside a black hole", ContentCategory.SPACE_ASTRONOMY, 0.85, []),
            "长城": ("How the Great Wall was built", ContentCategory.HISTORY_GEOGRAPHY, 0.8, []),
            "明星": ("Celebrity gossip roundup", ContentCategory.OTHER, 0.1, ["not_educational"]),
            "震惊": (
                "SHOCKING: scientists baffled",
                ContentCategory.SCIENCE_TECHNOLOGY,
                0.7,
                ["sensational"],
            ),
            "政策": (
                "Government policy debate",
                ContentCategory.HISTORY_GEOGRAPHY,
                0.7,
                ["political"],
            ),
            "冷知识": ("A quick trivia fact", ContentCategory.INTERESTING_FACTS, 0.4, []),
        }
        for key, (en, cat, score, flags) in table.items():
            if key in title:
                return VideoAnalysis(en, None, cat, score, flags, "fake", "fake-model")
        return VideoAnalysis(
            f"Translated: {title}",
            None,
            ContentCategory.SCIENCE_TECHNOLOGY,
            0.75,
            [],
            "fake",
            "fake-model",
        )


def make_creator_source(
    db: Session,
    *,
    url: str = "https://feeds.example.cn/lab.xml",
    source_type: SourceType = SourceType.RSS,
    config: dict | None = None,
    reliability: float = 0.8,
) -> tuple[Creator, Source]:
    creator = Creator(name="Science Lab", name_zh="科学实验室", reliability_score=reliability)
    db.add(creator)
    db.flush()
    source = Source(
        creator_id=creator.id,
        name="Lab feed",
        source_type=source_type,
        url=url,
        config=config or {"language": "zh", "max_items": 50},
        reliability_score=reliability,
    )
    db.add(source)
    db.commit()
    return creator, source


def add_licence(db: Session, creator: Creator, **overrides) -> Licence:
    now = datetime.now(UTC)
    fields = dict(
        creator_id=creator.id,
        reference="AGR-1",
        licence_type="written_agreement",
        status=RightsStatus.VERIFIED,
        valid_from=now - timedelta(days=10),
        expires_at=now + timedelta(days=365),
        allow_commercial_use=True,
        allow_translation=True,
        allow_editing=True,
        allow_derivative_works=True,
        allow_youtube=True,
        allow_facebook=True,
        territories_allowed=["WORLDWIDE"],
        attribution_required=True,
        attribution_text="Original by 科学实验室",
        evidence_storage_key="licences/x.pdf",
        evidence_sha256="a" * 64,
        verified_at=now,
    )
    fields.update(overrides)
    lic = Licence(**fields)
    db.add(lic)
    db.commit()
    return lic
