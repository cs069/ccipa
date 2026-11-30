"""Content production stages 09:00 (prepare) and 10:00 (fact-check).

prepare: SELECTED video -> pre-production rights check -> Content -> source media ->
         transcript -> translation + key facts -> SHORT and LONG original scripts
         (similarity guard) -> FACT_CHECKING
fact-check: extract claims from each script -> research with references -> validate the
         references ourselves -> regenerate once avoiding failed/uncertain claims ->
         FACT_CHECK_FAILED or AWAITING_REVIEW (or approved, when review is switched off).

Every stage is idempotent: it only does the steps that are still missing.
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai.content import (
    ContentAI,
    ContentAIError,
    ScriptBrief,
    ScriptDraft,
    get_content_ai,
)
from app.ai.references import validate
from app.ai.similarity import containment, word_count
from app.core.config import get_settings
from app.discovery.http import FetchError, SafeFetcher
from app.models import Content, FactCheckResult, Script, SourceVideo, User
from app.models.enums import (
    ContentCategory,
    ContentStatus,
    FactCheckVerdict,
    RightsCheckContext,
    ScriptStatus,
    SourceVideoStatus,
    UserRole,
    VideoFormat,
)
from app.production import media
from app.rights.engine import RightsUse, evaluate
from app.services import audit
from app.services.storage import get_storage
from app.video import ffmpeg

log = logging.getLogger(__name__)

PROMPT_VERSION = "script-1.0"
REGEN_SUFFIX = "-regen"
WORDS_PER_SECOND = 2.5
FAILING = (FactCheckVerdict.UNSUPPORTED, FactCheckVerdict.MISLEADING)
POSITIVE = (FactCheckVerdict.SUPPORTED, FactCheckVerdict.PARTIALLY_SUPPORTED)
FORMATS = (VideoFormat.SHORT, VideoFormat.LONG)


class ProductionError(Exception):
    pass


@dataclass
class StageReport:
    processed: int = 0
    advanced: int = 0
    blocked: int = 0
    failed: int = 0
    waiting: int = 0
    skipped: str | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers


def attribution_for(video: SourceVideo, licence: Any) -> str:
    if licence is not None and (licence.attribution_text or "").strip():
        return licence.attribution_text.strip()
    creator = video.source.creator
    who = creator.name if creator else video.source.name
    return f'Adapted with permission from "{video.title_original}" by {who}. Original: {video.url}'


def latest_script(db: Session, content: Content, fmt: VideoFormat) -> Script | None:
    return db.scalars(
        select(Script)
        .where(Script.content_id == content.id, Script.format == fmt)
        .order_by(Script.version.desc())
    ).first()


def approved_script(db: Session, content: Content, fmt: VideoFormat) -> Script | None:
    return db.scalars(
        select(Script).where(
            Script.content_id == content.id,
            Script.format == fmt,
            Script.status == ScriptStatus.APPROVED,
        )
    ).first()


def _next_version(db: Session, content: Content, fmt: VideoFormat) -> int:
    current = db.scalar(
        select(func.max(Script.version)).where(
            Script.content_id == content.id, Script.format == fmt
        )
    )
    return (current or 0) + 1


def save_script(
    db: Session,
    content: Content,
    fmt: VideoFormat,
    draft: ScriptDraft,
    *,
    model: str | None,
    prompt_version: str,
    similarity: float | None,
) -> Script:
    for old in db.scalars(
        select(Script).where(
            Script.content_id == content.id,
            Script.format == fmt,
            Script.status == ScriptStatus.DRAFT,
        )
    ):
        old.status = ScriptStatus.SUPERSEDED
    words = word_count(draft.full_text)
    script = Script(
        content_id=content.id,
        format=fmt,
        version=_next_version(db, content, fmt),
        status=ScriptStatus.DRAFT,
        title=draft.title[:300],
        hook=draft.hook,
        body=draft.body,
        conclusion=draft.conclusion,
        scene_plan=[{"narration": s.narration, "visual": s.visual} for s in draft.scenes],
        description=draft.description,
        tags=draft.tags,
        word_count=words,
        estimated_duration_seconds=round(words / WORDS_PER_SECOND),
        source_similarity=similarity,
        model=model,
        prompt_version=prompt_version,
    )
    db.add(script)
    db.flush()
    return script


def script_text(script: Script) -> str:
    if script.scene_plan:
        return " ".join(str(s.get("narration", "")) for s in script.scene_plan)
    return " ".join([script.hook, script.body, script.conclusion])


def _ai_name(ai: ContentAI) -> str:
    return getattr(ai, "model", None) or ai.name


def _fail(content: Content, status: ContentStatus, reason: str) -> None:
    content.status = status
    content.status_reason = reason[:2000]


def _video(db: Session, content: Content) -> SourceVideo:
    video = db.get(SourceVideo, content.source_video_id)
    if video is None:  # pragma: no cover - FK guarantees it
        raise ProductionError("source video missing")
    return video


# ----------------------------------------------------------------------------- creation


def start_content(db: Session, video: SourceVideo, actor: User | None = None) -> Content | None:
    """Create the Content record for a SELECTED video, after a pre-production rights check."""
    existing = db.scalars(select(Content).where(Content.source_video_id == video.id)).first()
    if existing:
        return existing
    if video.status != SourceVideoStatus.SELECTED:
        raise ProductionError(f"video {video.id} is {video.status.value}, not selected")
    decision = evaluate(
        db, video, RightsUse(), context=RightsCheckContext.PRE_PRODUCTION, actor=actor
    )
    if not decision.allowed:
        video.status = SourceVideoStatus.RIGHTS_BLOCKED
        video.status_reason = "; ".join(decision.reasons)[:2000]
        audit.record(
            db,
            "content.blocked_pre_production",
            actor=actor,
            entity_type="source_video",
            entity_id=video.id,
            details={"reasons": decision.reasons},
        )
        return None
    content = Content(
        source_video_id=video.id,
        licence_id=decision.licence.id if decision.licence else None,
        title=(video.title_en or video.title_original)[:300],
        category=video.category or video.source.default_category or ContentCategory.OTHER,
        status=ContentStatus.DRAFT,
        attribution_text=attribution_for(video, decision.licence),
        created_by_id=actor.id if actor else None,
    )
    db.add(content)
    video.status = SourceVideoStatus.IN_PRODUCTION
    db.flush()
    audit.record(
        db,
        "content.created",
        actor=actor,
        entity_type="content",
        entity_id=content.id,
        details={
            "source_video_id": video.id,
            "rights_check_id": decision.check.id if decision.check else None,
        },
    )
    return content


# ----------------------------------------------------------------------------- prepare


def _transcribe(db: Session, content: Content, ai: ContentAI, fetcher: SafeFetcher | None) -> None:
    video = _video(db, content)
    if content.source_transcript_zh:
        return
    asset = media.acquire(db, video, fetcher)
    if asset is None:
        if ai.is_demo:
            content.source_transcript_zh = ai.transcribe("", video.language)
            return
        raise ProductionError(
            "no source media: the partner feed has no media URL; upload the licensed file "
            "with POST /source-videos/{id}/media"
        )
    if not asset.asset_metadata.get("has_audio", True):
        content.source_transcript_zh = ""
        return
    parts: list[str] = []
    with (
        get_storage().local_path(asset.storage_key) as src,
        tempfile.TemporaryDirectory(prefix="ccipa-audio-") as tmp,
    ):
        for chunk in ffmpeg.extract_audio_chunks(src, tmp):
            parts.append(ai.transcribe(chunk, video.language))
    content.source_transcript_zh = "\n".join(p.strip() for p in parts if p.strip())


def _understand(db: Session, content: Content, ai: ContentAI) -> None:
    if content.source_translation_en and content.key_facts:
        return
    video = _video(db, content)
    u = ai.understand(
        video.title_original,
        video.description_original,
        content.source_transcript_zh,
        video.language,
    )
    content.source_translation_en = u.translation_en
    content.topic = u.topic[:300]
    content.key_facts = [
        {"claim": f.claim, "importance": f.importance, "questionable": False} for f in u.key_facts
    ] + [{"claim": q, "importance": "low", "questionable": True} for q in u.questionable]


def brief_for(
    content: Content,
    fmt: VideoFormat,
    avoid: list[str] | None = None,
    style_note: str | None = None,
) -> ScriptBrief:
    s = get_settings()
    seconds = s.short_target_seconds if fmt == VideoFormat.SHORT else s.long_target_minutes * 60
    facts = [f["claim"] for f in content.key_facts if not f.get("questionable")]
    questionable = [f["claim"] for f in content.key_facts if f.get("questionable")]
    brief = ScriptBrief(
        format=fmt,
        topic=content.topic or content.title,
        working_title=content.title,
        facts=facts,
        avoid_claims=questionable + list(avoid or []),
        attribution=content.attribution_text,
        target_words=int(seconds * WORDS_PER_SECOND),
    )
    if style_note:
        brief.style = f"{brief.style}. {style_note}"
    return brief


def write_script(
    db: Session,
    content: Content,
    fmt: VideoFormat,
    ai: ContentAI,
    avoid: list[str] | None = None,
    prompt_version: str = PROMPT_VERSION,
) -> Script:
    """Write a script; regenerate once with different wording if it is too close to the
    source. Raises ProductionError if the script is still too similar."""
    limit = get_settings().max_source_similarity
    source = content.source_translation_en or ""
    draft = ai.write_script(brief_for(content, fmt, avoid))
    sim = containment(draft.full_text, source)
    if sim > limit:
        draft = ai.write_script(
            brief_for(
                content,
                fmt,
                avoid,
                "IMPORTANT: the previous attempt followed the source wording too closely. Use a "
                "completely different structure and your own words.",
            )
        )
        sim = containment(draft.full_text, source)
        if sim > limit:
            raise ProductionError(
                f"{fmt.value} script is too similar to the source ({sim:.0%} of 5-word phrases "
                f"shared, limit {limit:.0%})"
            )
    return save_script(
        db, content, fmt, draft, model=_ai_name(ai), prompt_version=prompt_version, similarity=sim
    )


def prepare_content(
    db: Session, content: Content, ai: ContentAI, fetcher: SafeFetcher | None = None
) -> None:
    video = _video(db, content)
    decision = evaluate(
        db, video, RightsUse(), context=RightsCheckContext.PRE_PRODUCTION, content=content
    )
    if not decision.allowed:
        _fail(content, ContentStatus.BLOCKED, "rights: " + "; ".join(decision.reasons))
        return
    content.is_demo = content.is_demo or ai.is_demo
    content.ai_provider = ai.name
    content.status = ContentStatus.TRANSCRIBING
    _transcribe(db, content, ai, fetcher)
    _understand(db, content, ai)
    if not [f for f in content.key_facts if not f.get("questionable")]:
        _fail(content, ContentStatus.FAILED, "no usable facts were found in the source")
        return
    content.status = ContentStatus.SCRIPTING
    for fmt in FORMATS:
        if approved_script(db, content, fmt):
            continue
        latest = latest_script(db, content, fmt)
        if latest and latest.status == ScriptStatus.DRAFT:
            continue
        write_script(db, content, fmt, ai)
    content.status = ContentStatus.FACT_CHECKING
    content.status_reason = None


def stage_prepare(
    db: Session, ai: ContentAI | None = None, fetcher: SafeFetcher | None = None
) -> dict[str, Any]:
    report = StageReport()
    ai = ai or get_content_ai()
    if ai is None:
        report.skipped = "AI_PROVIDER is 'none': content production is switched off"
        return report.__dict__
    for video in db.scalars(
        select(SourceVideo).where(SourceVideo.status == SourceVideoStatus.SELECTED)
    ).all():
        if start_content(db, video) is None:
            report.blocked += 1
        db.commit()
    pending = db.scalars(select(Content).where(Content.status == ContentStatus.DRAFT)).all()
    for content in pending:
        report.processed += 1
        try:
            prepare_content(db, content, ai, fetcher)
        except ProductionError as exc:
            _fail(content, ContentStatus.FAILED, str(exc))
        except (ContentAIError, FetchError, media.MediaError, ffmpeg.FFmpegError) as exc:
            # Possibly transient: keep it in DRAFT so the next run retries.
            content.status = ContentStatus.DRAFT
            content.status_reason = f"retry pending: {exc}"[:2000]
            report.errors.append({"content_id": content.id, "error": str(exc)[:300]})
        if content.status == ContentStatus.FACT_CHECKING:
            report.advanced += 1
        elif content.status == ContentStatus.BLOCKED:
            report.blocked += 1
        elif content.status == ContentStatus.FAILED:
            report.failed += 1
        db.commit()
    return report.__dict__


# ----------------------------------------------------------------------------- fact check


@dataclass
class ScriptCheck:
    passed: bool
    failing: list[str]
    uncertain: list[str]
    supported: int
    total: int


def check_script(
    db: Session, content: Content, script: Script, ai: ContentAI, fetcher: SafeFetcher | None
) -> ScriptCheck:
    db.execute(delete(FactCheckResult).where(FactCheckResult.script_id == script.id))
    claims = [c.strip() for c in ai.extract_claims(script_text(script)) if c.strip()][:40]
    verdicts = ai.fact_check(claims, content.topic or content.title) if claims else []
    validate(verdicts, fetcher if fetcher is not None else SafeFetcher(), demo=ai.is_demo)
    for v in verdicts:
        db.add(
            FactCheckResult(
                content_id=content.id,
                script_id=script.id,
                claim=v.claim[:5000],
                verdict=v.verdict,
                confidence=max(0.0, min(1.0, v.confidence)),
                explanation=v.explanation,
                references=v.references,
                model=_ai_name(ai),
            )
        )
    db.flush()
    checked = {v.claim for v in verdicts}
    unchecked = [c for c in claims if c not in checked]
    failing = [v.claim for v in verdicts if v.verdict in FAILING]
    uncertain = [v.claim for v in verdicts if v.verdict == FactCheckVerdict.UNCERTAIN]
    uncertain += unchecked
    supported = sum(v.verdict in POSITIVE for v in verdicts)
    needed = min(get_settings().min_supported_claims, len(claims))
    passed = not failing and supported >= needed and len(claims) > 0
    return ScriptCheck(passed, failing, uncertain, supported, len(claims))


def fact_check_content(
    db: Session, content: Content, ai: ContentAI, fetcher: SafeFetcher | None = None
) -> None:
    notes: list[str] = []
    needs_review = get_settings().require_script_review
    for fmt in FORMATS:
        if approved_script(db, content, fmt):
            continue
        script = latest_script(db, content, fmt)
        if script is None or script.status != ScriptStatus.DRAFT:
            raise ProductionError(f"no draft {fmt.value} script to check")
        result = check_script(db, content, script, ai, fetcher)
        can_regen = (script.prompt_version or "").startswith(PROMPT_VERSION) and not (
            script.prompt_version or ""
        ).endswith(REGEN_SUFFIX)
        if (result.failing or result.uncertain or not result.passed) and can_regen:
            script = write_script(
                db,
                content,
                fmt,
                ai,
                avoid=result.failing + result.uncertain,
                prompt_version=PROMPT_VERSION + REGEN_SUFFIX,
            )
            result = check_script(db, content, script, ai, fetcher)
        if not result.passed:
            why = (
                f"{len(result.failing)} unsupported/misleading claim(s)"
                if result.failing
                else f"only {result.supported} of {result.total} claims supported"
            )
            script.review_notes = f"Fact-check failed: {why}."
            _fail(content, ContentStatus.FACT_CHECK_FAILED, f"{fmt.value} script: {why}")
            return
        if result.uncertain:
            needs_review = True
            script.review_notes = (
                f"{len(result.uncertain)} claim(s) could not be verified; a reviewer must "
                "confirm or remove them: " + " | ".join(result.uncertain)[:1500]
            )
            notes.append(f"{fmt.value}: {len(result.uncertain)} uncertain claim(s)")
    if needs_review:
        content.status = ContentStatus.AWAITING_REVIEW
        content.status_reason = "; ".join(notes) or "awaiting editorial review"
    else:
        for fmt in FORMATS:
            s = latest_script(db, content, fmt)
            if s and s.status == ScriptStatus.DRAFT:
                s.status = ScriptStatus.APPROVED
                s.reviewed_at = datetime.now(UTC)
        content.status = ContentStatus.NARRATION
        content.status_reason = "scripts auto-approved (REQUIRE_SCRIPT_REVIEW=false)"


def stage_fact_check(
    db: Session, ai: ContentAI | None = None, fetcher: SafeFetcher | None = None
) -> dict[str, Any]:
    report = StageReport()
    ai = ai or get_content_ai()
    if ai is None:
        report.skipped = "AI_PROVIDER is 'none': content production is switched off"
        return report.__dict__
    for content in db.scalars(
        select(Content).where(Content.status == ContentStatus.FACT_CHECKING)
    ).all():
        report.processed += 1
        try:
            fact_check_content(db, content, ai, fetcher)
        except ProductionError as exc:
            _fail(content, ContentStatus.FAILED, str(exc))
        except ContentAIError as exc:
            content.status_reason = f"retry pending: {exc}"[:2000]
            report.errors.append({"content_id": content.id, "error": str(exc)[:300]})
        if content.status in (ContentStatus.AWAITING_REVIEW, ContentStatus.NARRATION):
            report.advanced += 1
        elif content.status in (ContentStatus.FACT_CHECK_FAILED, ContentStatus.FAILED):
            report.failed += 1
        db.commit()
    return report.__dict__


# ----------------------------------------------------------------------------- review


def approve_script(
    db: Session,
    script: Script,
    user: User,
    *,
    override_reason: str | None,
    notes: str | None = None,
) -> Script:
    content = script.content
    if content.status in (ContentStatus.BLOCKED, ContentStatus.TAKEN_DOWN):
        raise ProductionError(f"content is {content.status.value}")
    if script.status != ScriptStatus.DRAFT:
        raise ProductionError(f"script is {script.status.value}, only drafts can be approved")
    latest = latest_script(db, content, script.format)
    if latest is None or latest.id != script.id:
        raise ProductionError("a newer version of this script exists")
    results = db.scalars(
        select(FactCheckResult).where(FactCheckResult.script_id == script.id)
    ).all()
    if not results:
        raise ProductionError("this script has not been fact-checked yet")
    failing = [r for r in results if r.verdict in FAILING]
    if failing:
        if not override_reason:
            raise ProductionError(
                f"{len(failing)} claim(s) failed fact-checking; fix the script or give an "
                "override reason (admin only)"
            )
        if user.role != UserRole.ADMIN:
            raise ProductionError("only an admin can override failed fact-checks")
        for r in failing:
            r.overridden_by_id = user.id
    for other in db.scalars(
        select(Script).where(
            Script.content_id == content.id,
            Script.format == script.format,
            Script.status == ScriptStatus.APPROVED,
        )
    ):
        other.status = ScriptStatus.SUPERSEDED
    db.flush()
    script.status = ScriptStatus.APPROVED
    script.reviewed_by_id = user.id
    script.reviewed_at = datetime.now(UTC)
    if notes or override_reason:
        script.review_notes = "\n".join(
            x
            for x in (
                script.review_notes,
                notes,
                f"Override: {override_reason}" if override_reason else None,
            )
            if x
        )
    if all(approved_script(db, content, f) or f == script.format for f in FORMATS):
        content.status = ContentStatus.NARRATION
        content.status_reason = None
    db.flush()
    return script


def reject_script(db: Session, script: Script, user: User, notes: str) -> Script:
    if script.status not in (ScriptStatus.DRAFT, ScriptStatus.APPROVED):
        raise ProductionError(f"script is {script.status.value}")
    script.status = ScriptStatus.REJECTED
    script.reviewed_by_id = user.id
    script.reviewed_at = datetime.now(UTC)
    script.review_notes = notes
    content = script.content
    if content.status not in (ContentStatus.BLOCKED, ContentStatus.TAKEN_DOWN):
        # Back to DRAFT: the next prepare run writes a fresh script for this format.
        content.status = ContentStatus.DRAFT
        content.status_reason = f"{script.format.value} script rejected: {notes}"[:2000]
    db.flush()
    return script


def edit_script(db: Session, script: Script, user: User, changes: dict[str, Any]) -> Script:
    """Save an editor's changes as a new version; it must pass fact-checking again."""
    content = script.content
    if content.status in (ContentStatus.BLOCKED, ContentStatus.TAKEN_DOWN):
        raise ProductionError(f"content is {content.status.value}")
    from app.ai.content import Scene

    scenes = changes.get("scenes")
    scene_objs = (
        [Scene(s["narration"], s["visual"]) for s in scenes]
        if scenes is not None
        else [
            Scene(str(s.get("narration", "")), str(s.get("visual", ""))) for s in script.scene_plan
        ]
    )
    draft = ScriptDraft(
        title=changes.get("title") or script.title,
        hook=changes.get("hook") or script.hook,
        body=changes.get("body") or script.body,
        conclusion=changes.get("conclusion") or script.conclusion,
        scenes=scene_objs,
        description=changes.get("description")
        if changes.get("description") is not None
        else (script.description or ""),
        tags=changes.get("tags") if changes.get("tags") is not None else list(script.tags),
    )
    sim = containment(draft.full_text, content.source_translation_en or "")
    if sim > get_settings().max_source_similarity:
        raise ProductionError(f"edited script is too similar to the source ({sim:.0%})")
    new = save_script(
        db,
        content,
        script.format,
        draft,
        model=f"edited by user {user.id}",
        prompt_version="manual",
        similarity=sim,
    )
    if script.status == ScriptStatus.APPROVED:
        script.status = ScriptStatus.SUPERSEDED
    content.status = ContentStatus.FACT_CHECKING
    content.status_reason = f"{script.format.value} script edited; re-checking facts"
    db.flush()
    return new


def retry_content(db: Session, content: Content) -> Content:
    if content.status not in (ContentStatus.FAILED, ContentStatus.FACT_CHECK_FAILED):
        raise ProductionError(f"content is {content.status.value}; only failed content can retry")
    for s in db.scalars(
        select(Script).where(Script.content_id == content.id, Script.status == ScriptStatus.DRAFT)
    ):
        s.status = ScriptStatus.REJECTED
        s.review_notes = (s.review_notes or "") + " [discarded on retry]"
    content.status = ContentStatus.DRAFT
    content.status_reason = "retry requested"
    db.flush()
    return content
