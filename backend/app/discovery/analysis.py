"""07:00 stage: translate titles, categorise, score and filter newly discovered videos."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.provider import REJECT_FLAGS, AIError, AnalysisProvider, get_analysis_provider
from app.core.config import get_settings
from app.models import SourceVideo
from app.models.enums import ContentCategory, SourceVideoStatus
from app.services import audit

log = logging.getLogger(__name__)


@dataclass
class AnalysisReport:
    analysed: int = 0
    rejected: int = 0
    failed: int = 0
    pending: int = 0
    note: str | None = None
    rejections: dict[str, int] = field(default_factory=dict)


def _reliability(video: SourceVideo) -> float:
    source = video.source
    scores = [source.reliability_score]
    if source.creator is not None:
        scores.append(source.creator.reliability_score)
    return min(scores)


def _recency(published_at: datetime | None, now: datetime, max_age_days: int) -> float:
    if published_at is None:
        return 0.5
    age = max(0.0, (now - published_at).total_seconds() / 86400)
    return max(0.0, 1.0 - age / max_age_days)


def decide(video: SourceVideo, now: datetime) -> list[tuple[str, str]]:
    """Return (code, explanation) rejection reasons; empty list = accept."""
    s = get_settings()
    reasons: list[tuple[str, str]] = []
    if video.category in (None, ContentCategory.OTHER):
        reasons.append(("off_topic", "not in a supported educational category"))
    flags = set((video.raw_metadata.get("analysis") or {}).get("flags", []))
    for flag in sorted(flags & REJECT_FLAGS):
        reasons.append((f"flag_{flag}", f"flagged: {flag}"))
    edu = video.educational_score or 0
    if edu < s.min_educational_score:
        reasons.append(
            (
                "low_educational_score",
                f"educational score {edu:.2f} below {s.min_educational_score:.2f}",
            )
        )
    rel = video.reliability_score or 0
    if rel < s.min_reliability_score:
        reasons.append(
            ("low_reliability", f"source reliability {rel:.2f} below {s.min_reliability_score:.2f}")
        )
    if video.published_at and (now - video.published_at).days > s.max_video_age_days:
        reasons.append(("stale", f"published more than {s.max_video_age_days} days ago"))
    return reasons


def analyse_pending(
    db: Session, provider: AnalysisProvider | None = None, limit: int = 200
) -> AnalysisReport:
    provider = provider or get_analysis_provider()
    pending = db.scalars(
        select(SourceVideo)
        .where(SourceVideo.status == SourceVideoStatus.DISCOVERED)
        .order_by(SourceVideo.discovered_at, SourceVideo.id)
        .limit(limit)
    ).all()
    report = AnalysisReport()
    if provider is None:
        report.pending = len(pending)
        report.note = "AI provider not configured (AI_PROVIDER=none); videos wait in DISCOVERED"
        return report

    settings = get_settings()
    now = datetime.now(UTC)
    for video in pending:
        try:
            result = provider.analyse_video(
                video.title_original, video.description_original, video.language
            )
        except AIError as exc:
            report.failed += 1
            video.status_reason = f"analysis failed, will retry: {str(exc)[:300]}"
            db.commit()
            continue
        video.title_en = result.title_en[:1000]
        video.description_en = result.description_en
        video.category = result.category
        video.educational_score = round(result.educational_score, 4)
        video.reliability_score = round(_reliability(video), 4)
        video.raw_metadata = {
            **video.raw_metadata,
            "analysis": {
                "flags": result.flags,
                "rationale": result.rationale,
                "model": result.model,
                "analysed_at": now.isoformat(),
            },
        }
        recency = _recency(video.published_at, now, settings.max_video_age_days)
        video.selection_score = round(
            0.6 * video.educational_score + 0.3 * video.reliability_score + 0.1 * recency, 4
        )
        reasons = decide(video, now)
        if reasons:
            video.status = SourceVideoStatus.REJECTED
            video.status_reason = "; ".join(msg for _, msg in reasons)
            report.rejected += 1
            for code, _ in reasons:
                report.rejections[code] = report.rejections.get(code, 0) + 1
        else:
            video.status = SourceVideoStatus.ANALYSED
            video.status_reason = None
            report.analysed += 1
        db.commit()
    audit.record(db, "discovery.analysed", details=report.__dict__)
    db.commit()
    return report
