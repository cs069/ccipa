"""AI provider for content production: transcription, understanding, scripts, fact-checks.

Implementations
* OpenAIContentAI: Whisper transcription, Chat Completions with strict JSON schemas, and the
  Responses API with web search for fact-checking. NOT yet verified against the live API.
* DemoContentAI: an offline, deterministic stand-in so the whole pipeline can be tried
  locally without any key. Everything it produces is marked demo, it is refused in
  production, and publishing refuses demo content.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

from app.core.config import get_settings
from app.models.enums import FactCheckVerdict, VideoFormat


class ContentAIError(Exception):
    pass


@dataclass
class Fact:
    claim: str
    importance: Literal["high", "medium", "low"] = "medium"


@dataclass
class Understanding:
    translation_en: str
    topic: str
    key_facts: list[Fact]
    questionable: list[str] = field(default_factory=list)


@dataclass
class ScriptBrief:
    format: VideoFormat
    topic: str
    working_title: str
    facts: list[str]
    avoid_claims: list[str]
    attribution: str | None
    target_words: int
    style: str = "clear, curious, friendly educational explainer"


@dataclass
class Scene:
    narration: str
    visual: str


@dataclass
class ScriptDraft:
    title: str
    hook: str
    body: str
    conclusion: str
    scenes: list[Scene]
    description: str
    tags: list[str]

    @property
    def full_text(self) -> str:
        return " ".join(s.narration for s in self.scenes) or " ".join(
            [self.hook, self.body, self.conclusion]
        )


@dataclass
class ClaimVerdict:
    claim: str
    verdict: FactCheckVerdict
    confidence: float
    explanation: str
    references: list[dict[str, Any]] = field(default_factory=list)


class ContentAI(Protocol):
    name: str
    is_demo: bool

    def transcribe(self, audio_path: str, language: str) -> str: ...
    def understand(
        self, title: str, description: str | None, transcript: str | None, language: str
    ) -> Understanding: ...
    def write_script(self, brief: ScriptBrief) -> ScriptDraft: ...
    def extract_claims(self, script_text: str) -> list[str]: ...
    def fact_check(self, claims: list[str], topic: str) -> list[ClaimVerdict]: ...


# --------------------------------------------------------------------------- schemas


class _FactSchema(BaseModel):
    claim: str = Field(min_length=3, max_length=600)
    importance: Literal["high", "medium", "low"]


class _UnderstandingSchema(BaseModel):
    translation_en: str
    topic: str = Field(min_length=2, max_length=300)
    key_facts: list[_FactSchema]
    questionable: list[str]


class _SceneSchema(BaseModel):
    narration: str = Field(min_length=1, max_length=2000)
    visual: str = Field(min_length=1, max_length=300)


class _ScriptSchema(BaseModel):
    title: str = Field(min_length=3, max_length=100)
    hook: str
    body: str
    conclusion: str
    scenes: list[_SceneSchema] = Field(min_length=2, max_length=60)
    description: str = Field(max_length=4500)
    tags: list[str] = Field(max_length=30)


class _ClaimsSchema(BaseModel):
    claims: list[str]


class _ReferenceSchema(BaseModel):
    title: str
    url: str
    publisher: str
    kind: Literal["primary", "academic", "institution", "reference", "news", "other"]


class _VerdictSchema(BaseModel):
    claim: str
    verdict: FactCheckVerdict
    confidence: float = Field(ge=0, le=1)
    explanation: str
    references: list[_ReferenceSchema]


class _VerdictsSchema(BaseModel):
    verdicts: list[_VerdictSchema]


def _strict(name: str, model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic JSON schema -> OpenAI strict structured-output schema."""
    schema = model.model_json_schema()
    drop = (
        "title",
        "default",
        "maxLength",
        "minLength",
        "maxItems",
        "minItems",
        "minimum",
        "maximum",
    )

    def fix(node: Any) -> Any:
        if isinstance(node, list):
            return [fix(v) for v in node]
        if not isinstance(node, dict):
            return node
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key in drop:
                continue
            if key in ("properties", "$defs"):
                # Keys here are field / definition names, not schema keywords.
                out[key] = {k: fix(v) for k, v in value.items()}
            else:
                out[key] = fix(value)
        if out.get("type") == "object" and "properties" in out:
            out["additionalProperties"] = False
            out["required"] = list(out["properties"])
        return out

    return {"name": name, "strict": True, "schema": fix(schema)}


def _parse(model: type[BaseModel], raw: str | None) -> Any:
    if not raw:
        raise ContentAIError("AI returned an empty response")
    try:
        return model.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ContentAIError(f"AI returned invalid output: {exc}") from exc


UNDERSTAND_PROMPT = """You analyse a licensed Chinese educational video (title, description and
transcript). Return JSON:
- translation_en: faithful English translation of the transcript (or of title+description if
  there is no transcript). Translate; do not summarise or embellish.
- topic: the educational topic in a short phrase.
- key_facts: the factual claims the video makes that an explainer would rely on, each restated
  neutrally in English, with importance high/medium/low.
- questionable: claims in the source that look inaccurate, exaggerated, pseudo-scientific,
  political or unverifiable."""

SCRIPT_PROMPT = """Write an ORIGINAL English educational narration script.
Rules:
- Start with a short, genuine hook (no clickbait, no false urgency), explain clearly, give useful
  context in your own words, and end with a concise conclusion.
- Use ONLY the facts provided. Never introduce new factual claims, numbers, names or dates.
  If a fact is described as uncertain, present it as uncertain ("scientists think", "may").
- Do not use or mention any claim listed under avoid_claims.
- Do not translate or paraphrase the source narration sentence by sentence; this must be a new
  explanation with its own structure and wording.
- No political content, no medical advice, no sensationalism.
- scenes: split the narration into scenes; narration = exactly the words spoken, visual = a
  short description of an original graphic or diagram to show (no copyrighted footage).
- description: a platform description (2-4 sentences) that ends with the attribution line given.
- tags: 5-15 relevant lowercase tags."""

CLAIMS_PROMPT = """List every distinct, checkable factual claim made in this narration script
(numbers, dates, names, causal or scientific statements). Restate each as a standalone sentence.
Ignore opinions, questions and rhetorical phrases. Return {"claims": [...]}."""

FACT_CHECK_PROMPT = """You are a careful fact-checker. For each claim, research it using reliable
sources, preferring primary sources, peer-reviewed/academic publications and reputable
institutions (space agencies, universities, standards bodies, museums, encyclopaedias).
For each claim return: verdict (supported | partially_supported | unsupported | misleading |
uncertain), confidence 0..1, a one-paragraph explanation distinguishing established fact from
uncertainty, and 1-3 references with real, working URLs you actually consulted. Never invent
URLs. If you cannot find a reliable source, use verdict "uncertain" with no references."""


class OpenAIContentAI:
    name = "openai"
    is_demo = False

    def __init__(self) -> None:
        from openai import OpenAI

        s = get_settings()
        if not (s.openai_api_key and s.openai_model):
            raise ContentAIError("OPENAI_API_KEY and OPENAI_MODEL must be set")
        self.settings = s
        self.model = s.openai_model
        self.client = OpenAI(
            api_key=s.openai_api_key,
            base_url=s.openai_base_url,
            timeout=s.openai_timeout_seconds,
            max_retries=2,
        )

    def _json(self, system: str, user: str, name: str, model: type[BaseModel]) -> Any:
        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={"type": "json_schema", "json_schema": _strict(name, model)},
                temperature=0.3,
            )
        except Exception as exc:
            raise ContentAIError(f"OpenAI request failed: {type(exc).__name__}: {exc}") from exc
        return _parse(model, resp.choices[0].message.content if resp.choices else None)

    def transcribe(self, audio_path: str, language: str) -> str:
        try:
            with open(audio_path, "rb") as fh:
                result = self.client.audio.transcriptions.create(
                    model=self.settings.openai_transcribe_model,
                    file=fh,
                    language=language[:2] if language else None,
                )
        except Exception as exc:
            raise ContentAIError(f"Transcription failed: {type(exc).__name__}: {exc}") from exc
        return getattr(result, "text", "") or ""

    def understand(
        self, title: str, description: str | None, transcript: str | None, language: str
    ) -> Understanding:
        user = json.dumps(
            {
                "language": language,
                "title": title,
                "description": (description or "")[:4000],
                "transcript": (transcript or "")[:60000],
            },
            ensure_ascii=False,
        )
        r = self._json(UNDERSTAND_PROMPT, user, "understanding", _UnderstandingSchema)
        return Understanding(
            translation_en=r.translation_en,
            topic=r.topic,
            key_facts=[Fact(f.claim, f.importance) for f in r.key_facts],
            questionable=list(r.questionable),
        )

    def write_script(self, brief: ScriptBrief) -> ScriptDraft:
        user = json.dumps(
            {
                "format": brief.format.value,
                "target_words": brief.target_words,
                "topic": brief.topic,
                "working_title": brief.working_title,
                "style": brief.style,
                "facts": brief.facts,
                "avoid_claims": brief.avoid_claims,
                "attribution_line": brief.attribution or "",
            },
            ensure_ascii=False,
        )
        r = self._json(SCRIPT_PROMPT, user, "script", _ScriptSchema)
        return ScriptDraft(
            title=r.title,
            hook=r.hook,
            body=r.body,
            conclusion=r.conclusion,
            scenes=[Scene(s.narration, s.visual) for s in r.scenes],
            description=r.description,
            tags=[t.lower() for t in r.tags],
        )

    def extract_claims(self, script_text: str) -> list[str]:
        return self._json(CLAIMS_PROMPT, script_text, "claims", _ClaimsSchema).claims

    def fact_check(self, claims: list[str], topic: str) -> list[ClaimVerdict]:
        if not claims:
            return []
        user = json.dumps({"topic": topic, "claims": claims}, ensure_ascii=False)
        fmt = {"type": "json_schema", **_strict("verdicts", _VerdictsSchema)}
        try:
            if self.settings.openai_fact_check_web_search:
                resp = self.client.responses.create(
                    model=self.model,
                    instructions=FACT_CHECK_PROMPT,
                    input=user,
                    tools=[{"type": self.settings.openai_web_search_tool}],
                    text={"format": fmt},
                )
                raw = resp.output_text
            else:
                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": FACT_CHECK_PROMPT},
                        {"role": "user", "content": user},
                    ],
                    response_format={
                        "type": "json_schema",
                        "json_schema": _strict("verdicts", _VerdictsSchema),
                    },
                    temperature=0,
                )
                raw = resp.choices[0].message.content if resp.choices else None
        except Exception as exc:
            raise ContentAIError(f"Fact-check request failed: {type(exc).__name__}: {exc}") from exc
        parsed = _parse(_VerdictsSchema, raw)
        return [
            ClaimVerdict(
                v.claim,
                v.verdict,
                v.confidence,
                v.explanation,
                [r.model_dump() for r in v.references],
            )
            for v in parsed.verdicts
        ]


class DemoContentAI:
    """Offline stand-in for local testing. Output is generic and explicitly labelled DEMO."""

    name = "demo"
    is_demo = True

    def transcribe(self, audio_path: str, language: str) -> str:
        return "[DEMO transcript: no speech recognition was performed]"

    def understand(
        self, title: str, description: str | None, transcript: str | None, language: str
    ) -> Understanding:
        topic = title.strip()[:120] or "an everyday science question"
        return Understanding(
            translation_en=f"[DEMO translation of: {title}] {description or ''}".strip(),
            topic=f"DEMO: {topic}",
            key_facts=[
                Fact("DEMO fact one about the topic.", "high"),
                Fact("DEMO fact two about the topic.", "medium"),
                Fact("DEMO fact three about the topic.", "low"),
            ],
            questionable=[],
        )

    def write_script(self, brief: ScriptBrief) -> ScriptDraft:
        n = 3 if brief.format == VideoFormat.SHORT else 8
        scenes = [
            Scene(
                f"[DEMO] Scene {i + 1} explains part {i + 1} of {brief.topic}. "
                "This narration is placeholder text for local testing only.",
                f"Original diagram {i + 1}",
            )
            for i in range(n)
        ]
        return ScriptDraft(
            title=(
                brief.working_title
                if brief.working_title.startswith("[DEMO]")
                else f"[DEMO] {brief.working_title}"
            )[:100],
            hook=scenes[0].narration,
            body=" ".join(s.narration for s in scenes[1:-1]),
            conclusion=scenes[-1].narration,
            scenes=scenes,
            description=f"DEMO script generated offline for testing. {brief.attribution or ''}",
            tags=["demo", "ccipa"],
        )

    def extract_claims(self, script_text: str) -> list[str]:
        return ["DEMO fact one about the topic.", "DEMO fact two about the topic."]

    def fact_check(self, claims: list[str], topic: str) -> list[ClaimVerdict]:
        return [
            ClaimVerdict(
                c,
                FactCheckVerdict.SUPPORTED,
                0.99,
                "DEMO verdict: no real fact-check was performed.",
                [
                    {
                        "title": "Demo reference",
                        "url": "https://example.org/demo",
                        "publisher": "demo",
                        "kind": "other",
                        "demo": True,
                    }
                ],
            )
            for c in claims
        ]


_override: ContentAI | None = None


def set_content_ai(provider: ContentAI | None) -> None:
    global _override
    _override = provider


def get_content_ai() -> ContentAI | None:
    if _override is not None:
        return _override
    mode = get_settings().ai_provider
    if mode == "openai":
        return OpenAIContentAI()
    if mode == "demo":
        return DemoContentAI()
    return None
