"""AI provider interface for discovery-time analysis.

Phase 3 needs one call per new video: translate the Chinese title/description and
classify it. Phase 5 extends this module with transcription, fact-checking and script
generation. Tests use an in-memory fake; nothing here is exercised against the live
OpenAI API until you configure a key and run it yourself.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel, Field, ValidationError

from app.core.config import get_settings
from app.models.enums import ContentCategory

# Flags that make a video ineligible regardless of score.
REJECT_FLAGS = frozenset(
    {"political", "sensational", "misleading_risk", "not_educational", "unsafe", "medical_advice"}
)
ALL_FLAGS = sorted(
    REJECT_FLAGS | {"needs_fact_check", "contains_third_party_footage", "contains_music"}
)


class AIError(Exception):
    pass


@dataclass
class VideoAnalysis:
    title_en: str
    description_en: str | None
    category: ContentCategory
    educational_score: float
    flags: list[str] = field(default_factory=list)
    rationale: str = ""
    model: str = ""


class AnalysisProvider(Protocol):
    def analyse_video(
        self, title: str, description: str | None, language: str
    ) -> VideoAnalysis: ...


class _AnalysisSchema(BaseModel):
    title_en: str = Field(min_length=1, max_length=500)
    description_en: str | None = Field(default=None, max_length=5000)
    category: ContentCategory
    educational_score: float = Field(ge=0, le=1)
    flags: list[str]
    rationale: str = Field(max_length=2000)


SYSTEM_PROMPT = f"""You review metadata of videos from licensed Chinese educational creators.
Return JSON only.
1. title_en: a faithful, plain English translation of the title. Do not add claims, hype or
   clickbait that is not in the original.
2. description_en: a faithful English translation of the description (shortened to at most
   ~600 characters if long), or null if there is none.
3. category: one of {[c.value for c in ContentCategory]}. Use "other" for anything that is not
   educational/factual (entertainment, news, politics, advertising, lifestyle...).
4. educational_score: 0..1, how much genuine, explainable educational value the topic has.
5. flags: any of {ALL_FLAGS} that apply. Use "political" for political or geopolitical
   content, "sensational" for exaggerated/clickbait framing, "misleading_risk" when the title
   or description makes claims that look doubtful or pseudo-scientific.
6. rationale: one or two sentences explaining the category, score and flags."""

_JSON_SCHEMA = {
    "name": "video_analysis",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "title_en",
            "description_en",
            "category",
            "educational_score",
            "flags",
            "rationale",
        ],
        "properties": {
            "title_en": {"type": "string"},
            "description_en": {"type": ["string", "null"]},
            "category": {"type": "string", "enum": [c.value for c in ContentCategory]},
            "educational_score": {"type": "number"},
            "flags": {"type": "array", "items": {"type": "string", "enum": ALL_FLAGS}},
            "rationale": {"type": "string"},
        },
    },
}


def parse_analysis(raw: str, model: str) -> VideoAnalysis:
    try:
        data = _AnalysisSchema.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise AIError(f"AI returned an invalid analysis: {exc}") from exc
    flags = sorted({f for f in data.flags if f in ALL_FLAGS})
    return VideoAnalysis(
        title_en=data.title_en.strip(),
        description_en=data.description_en,
        category=data.category,
        educational_score=data.educational_score,
        flags=flags,
        rationale=data.rationale,
        model=model,
    )


class OpenAIProvider:
    """OpenAI Chat Completions with a strict JSON schema. Not yet verified against the live API."""

    def __init__(self) -> None:
        from openai import OpenAI

        s = get_settings()
        if not (s.openai_api_key and s.openai_model):
            raise AIError("OPENAI_API_KEY and OPENAI_MODEL must be set")
        self.model = s.openai_model
        self.client = OpenAI(
            api_key=s.openai_api_key,
            base_url=s.openai_base_url,
            timeout=s.openai_timeout_seconds,
            max_retries=2,
        )

    def analyse_video(self, title: str, description: str | None, language: str) -> VideoAnalysis:
        user = json.dumps(
            {"language": language, "title": title, "description": (description or "")[:4000]},
            ensure_ascii=False,
        )
        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user},
                ],
                response_format={"type": "json_schema", "json_schema": _JSON_SCHEMA},
                temperature=0,
            )
        except Exception as exc:  # SDK raises many types; surface one
            raise AIError(f"OpenAI request failed: {type(exc).__name__}: {exc}") from exc
        content = resp.choices[0].message.content if resp.choices else None
        if not content:
            raise AIError("OpenAI returned an empty response")
        return parse_analysis(content, self.model)


_override: AnalysisProvider | None = None


def set_analysis_provider(provider: AnalysisProvider | None) -> None:
    """Override the provider (tests)."""
    global _override
    _override = provider


class DemoAnalysisProvider:
    """Offline stand-in for local trials (AI_PROVIDER=demo). It does not judge content: every
    video gets a neutral category and a passing score, marked DEMO in its rationale. Rights
    checks still apply in full."""

    def analyse_video(self, title: str, description: str | None, language: str) -> VideoAnalysis:
        return VideoAnalysis(
            title_en=f"[DEMO] {title}"[:500],
            description_en=f"[DEMO translation] {description}" if description else None,
            category=ContentCategory.EDUCATIONAL_DISCOVERIES,
            educational_score=0.8,
            flags=[],
            rationale="DEMO analysis: no AI model was used.",
            model="demo",
        )


def get_analysis_provider() -> AnalysisProvider | None:
    if _override is not None:
        return _override
    mode = get_settings().ai_provider
    if mode == "openai":
        return OpenAIProvider()
    if mode == "demo":
        return DemoAnalysisProvider()
    return None
