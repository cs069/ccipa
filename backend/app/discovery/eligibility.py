"""08:00 stage, part 1: discovery-time rights pre-check.

A video becomes ELIGIBLE only if a VERIFIED licence covering it (video-, source- or
creator-wide) is currently valid and grants translation, editing, derivative works and at
least one target platform, with a territory and any required attribution recorded.
Anything else is RIGHTS_BLOCKED with the reasons recorded in an immutable rights_checks row.

This is deliberately conservative and independent of platform and territory specifics. The
full rights engine (Phase 4) runs again before production and immediately before every
upload, for the exact platform, territory, music and footage involved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Licence, RightsCheck, SourceVideo
from app.models.enums import RightsCheckContext, RightsStatus, SourceVideoStatus

ENGINE_VERSION = "discovery-precheck-1"


@dataclass
class PrecheckReport:
    eligible: int = 0
    blocked: int = 0
    newly_eligible: list[int] = field(default_factory=list)


def candidate_licences(db: Session, video: SourceVideo) -> list[Licence]:
    source = video.source
    scope = [
        Licence.source_video_id == video.id,
        and_(Licence.source_video_id.is_(None), Licence.source_id == source.id),
    ]
    if source.creator_id is not None:
        scope.append(
            and_(
                Licence.source_video_id.is_(None),
                Licence.source_id.is_(None),
                Licence.creator_id == source.creator_id,
            )
        )
    return list(db.scalars(select(Licence).where(or_(*scope)).order_by(Licence.id)))


def evaluate(lic: Licence, now: datetime) -> dict[str, dict[str, object]]:
    def check(passed: bool, detail: str) -> dict[str, object]:
        return {"passed": bool(passed), "detail": detail}

    return {
        "licence_status_verified": check(
            lic.status == RightsStatus.VERIFIED, f"status is {lic.status.value}"
        ),
        "within_validity_window": check(
            lic.valid_from <= now and (lic.expires_at is None or lic.expires_at > now),
            f"valid {lic.valid_from.date()} to "
            f"{lic.expires_at.date() if lic.expires_at else 'open-ended'}",
        ),
        "translation": check(lic.allow_translation, "translation permission"),
        "editing": check(lic.allow_editing, "editing permission"),
        "derivative_works": check(lic.allow_derivative_works, "derivative-works permission"),
        "any_platform": check(
            lic.allow_youtube or lic.allow_facebook, "YouTube or Facebook publication permission"
        ),
        "territory": check(bool(lic.territories_allowed), "at least one territory granted"),
        "attribution": check(
            not lic.attribution_required or bool((lic.attribution_text or "").strip()),
            "attribution text when required",
        ),
        "evidence_present": check(bool(lic.evidence_sha256), "licence evidence on file"),
    }


def precheck_video(db: Session, video: SourceVideo, now: datetime) -> bool:
    best: tuple[Licence | None, dict[str, dict[str, object]]] = (None, {})
    for lic in candidate_licences(db, video):
        results = evaluate(lic, now)
        if all(r["passed"] for r in results.values()):
            best = (lic, results)
            break
        # keep the licence with the fewest failures as the explanation
        if best[0] is None or sum(not r["passed"] for r in results.values()) < sum(
            not r["passed"] for r in best[1].values()
        ):
            best = (lic, results)

    lic, results = best
    passed = lic is not None and all(r["passed"] for r in results.values())
    if lic is None:
        reasons = ["no licence on record for this creator, source or video"]
        results = {"licence_exists": {"passed": False, "detail": reasons[0]}}
    else:
        reasons = [f"{name}: {r['detail']}" for name, r in results.items() if not r["passed"]]
        results = {"licence_exists": {"passed": True, "detail": f"licence {lic.id}"}, **results}

    db.add(
        RightsCheck(
            source_video_id=video.id,
            licence_id=lic.id if lic else None,
            context=RightsCheckContext.DISCOVERY,
            status=RightsStatus.VERIFIED if passed else RightsStatus.BLOCKED,
            results=results,
            reasons=reasons,
            engine_version=ENGINE_VERSION,
        )
    )
    if passed:
        video.status = SourceVideoStatus.ELIGIBLE
        video.status_reason = None
    else:
        video.status = SourceVideoStatus.RIGHTS_BLOCKED
        video.status_reason = "rights: " + "; ".join(reasons)
    return passed


def precheck_all(db: Session) -> PrecheckReport:
    now = datetime.now(UTC)
    since = now - timedelta(days=get_settings().rights_recheck_days)
    videos = db.scalars(
        select(SourceVideo)
        .where(
            SourceVideo.status.in_(
                [
                    SourceVideoStatus.ANALYSED,
                    SourceVideoStatus.RIGHTS_BLOCKED,
                    SourceVideoStatus.ELIGIBLE,
                ]
            ),
            SourceVideo.discovered_at >= since,
        )
        .order_by(SourceVideo.id)
    ).all()
    report = PrecheckReport()
    for video in videos:
        was = video.status
        if precheck_video(db, video, now):
            report.eligible += 1
            if was != SourceVideoStatus.ELIGIBLE:
                report.newly_eligible.append(video.id)
        else:
            report.blocked += 1
    db.commit()
    return report
