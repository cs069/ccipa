"""Rights engine: decides whether a specific use of a source video is permitted.

Principles
* Deny by default. A use is VERIFIED only when every applicable check passes on one licence.
* Ambiguity blocks: missing data (no territory, no evidence, unknown asset licence) fails.
* EXPIRED / REVOKED propagate from the licence so the reason is obvious; everything else is
  BLOCKED.
* Every evaluation is stored as an immutable rights_checks row with per-check results and the
  engine version, giving an audit trail of why something was or was not allowed.

Uses
* discovery / pre-production: platform=None means "at least one platform", territory=None
  means "at least one territory".
* pre-publish: a concrete platform, and territory "WORLDWIDE" — a public upload is visible
  everywhere, so the licence must cover worldwide distribution without exclusions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Content,
    CopyrightComplaint,
    Licence,
    MediaAsset,
    RightsCheck,
    SourceVideo,
    User,
)
from app.models.enums import (
    ComplaintStatus,
    MediaAssetType,
    Platform,
    RightsCheckContext,
    RightsStatus,
)

ENGINE_VERSION = "rights-engine-1.0"
WORLDWIDE = "WORLDWIDE"
OPEN_COMPLAINT = (ComplaintStatus.OPEN, ComplaintStatus.UNDER_REVIEW, ComplaintStatus.UPHELD)
THIRD_PARTY_TYPES = (MediaAssetType.LICENSED_FOOTAGE, MediaAssetType.MUSIC)


@dataclass(frozen=True)
class RightsUse:
    platform: Platform | None = None
    territory: str | None = None
    commercial: bool | None = None  # None -> CHANNELS_MONETISED setting
    uses_source_clips: bool = False  # re-uses footage/audio of the source video itself


@dataclass
class RightsDecision:
    status: RightsStatus
    licence: Licence | None
    results: dict[str, dict[str, object]]
    reasons: list[str]
    check: RightsCheck | None = None
    extra: dict[str, object] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.status == RightsStatus.VERIFIED


def _check(passed: bool, detail: str) -> dict[str, object]:
    return {"passed": bool(passed), "detail": detail}


def candidate_licences(db: Session, video: SourceVideo) -> list[Licence]:
    """Licences whose scope covers the video: exact video, its source, or creator-wide."""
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
    # Most specific scope first, then newest.
    rows = list(db.scalars(select(Licence).where(or_(*scope))))
    rows.sort(key=lambda lic: (lic.source_video_id is None, lic.source_id is None, -lic.id))
    return rows


def territory_ok(lic: Licence, territory: str | None) -> tuple[bool, str]:
    allowed = set(lic.territories_allowed or [])
    excluded = set(lic.territories_excluded or [])
    if territory is None:
        return bool(allowed), "at least one territory granted"
    if territory == WORLDWIDE:
        ok = WORLDWIDE in allowed and not excluded
        return ok, "worldwide distribution without excluded territories"
    ok = (WORLDWIDE in allowed or territory in allowed) and territory not in excluded
    return ok, f"territory {territory}"


def evaluate_licence(
    lic: Licence, video: SourceVideo, use: RightsUse, now: datetime
) -> dict[str, dict[str, object]]:
    commercial = get_settings().channels_monetised if use.commercial is None else use.commercial
    creator = video.source.creator
    results = {
        "licence_status_verified": _check(
            lic.status == RightsStatus.VERIFIED, f"licence status is {lic.status.value}"
        ),
        "within_validity_window": _check(
            lic.valid_from <= now and (lic.expires_at is None or lic.expires_at > now),
            f"valid {lic.valid_from.date()} to "
            f"{lic.expires_at.date() if lic.expires_at else 'open-ended'}",
        ),
        "creator_permission": _check(
            creator is None
            or (creator.is_active and lic.creator_id == creator.id)
            or video.source.creator_id is None,
            "licence granted by the video's (active) creator",
        ),
        "translation": _check(lic.allow_translation, "permission to translate"),
        "editing": _check(lic.allow_editing, "permission to edit"),
        "derivative_works": _check(
            lic.allow_derivative_works, "permission to create derivative works"
        ),
        "evidence_present": _check(bool(lic.evidence_sha256), "licence evidence on file"),
        "attribution": _check(
            not lic.attribution_required or bool((lic.attribution_text or "").strip()),
            "attribution text recorded when attribution is required",
        ),
    }
    if commercial:
        results["commercial_use"] = _check(
            lic.allow_commercial_use, "commercial use (monetised channels)"
        )
    if use.platform == Platform.YOUTUBE:
        results["platform_youtube"] = _check(lic.allow_youtube, "YouTube publication")
    elif use.platform == Platform.FACEBOOK:
        results["platform_facebook"] = _check(lic.allow_facebook, "Facebook publication")
    else:
        results["any_platform"] = _check(
            lic.allow_youtube or lic.allow_facebook, "YouTube or Facebook publication"
        )
    ok, detail = territory_ok(lic, use.territory)
    results["territory"] = _check(ok, detail)
    if use.uses_source_clips:
        results["source_music_cleared"] = _check(
            lic.music_cleared, "music in source footage cleared"
        )
        results["source_footage_cleared"] = _check(
            lic.third_party_footage_cleared, "third-party footage in source cleared"
        )
    return results


def asset_results(
    db: Session, content: Content | None, use: RightsUse, now: datetime
) -> dict[str, dict[str, object]]:
    """Every licensed footage / music asset in the content needs its own valid licence."""
    if content is None:
        return {}
    assets = db.scalars(
        select(MediaAsset).where(
            MediaAsset.content_id == content.id, MediaAsset.asset_type.in_(THIRD_PARTY_TYPES)
        )
    )
    out: dict[str, dict[str, object]] = {}
    for asset in assets:
        lic = db.get(Licence, asset.licence_id) if asset.licence_id else None
        name = f"asset_{asset.id}_{asset.asset_type.value}"
        if lic is None:
            out[name] = _check(False, "no licence recorded for this asset")
            continue
        ok = (
            lic.status == RightsStatus.VERIFIED
            and lic.valid_from <= now
            and (lic.expires_at is None or lic.expires_at > now)
            and territory_ok(lic, use.territory)[0]
        )
        if use.platform == Platform.YOUTUBE:
            ok = ok and lic.allow_youtube
        elif use.platform == Platform.FACEBOOK:
            ok = ok and lic.allow_facebook
        if asset.asset_type == MediaAssetType.MUSIC:
            ok = ok and lic.music_cleared
        else:
            ok = ok and lic.third_party_footage_cleared
        out[name] = _check(ok, f"asset licence {lic.id} ({lic.status.value})")
    return out


def open_complaints(db: Session, video: SourceVideo, content: Content | None) -> int:
    conds = [CopyrightComplaint.source_video_id == video.id]
    if content is not None:
        conds.append(CopyrightComplaint.content_id == content.id)
    return len(
        db.scalars(
            select(CopyrightComplaint.id).where(
                or_(*conds), CopyrightComplaint.status.in_(OPEN_COMPLAINT)
            )
        ).all()
    )


def evaluate(
    db: Session,
    video: SourceVideo,
    use: RightsUse,
    *,
    context: RightsCheckContext,
    content: Content | None = None,
    publishing_job_id: int | None = None,
    actor: User | None = None,
    now: datetime | None = None,
    record: bool = True,
) -> RightsDecision:
    now = now or datetime.now(UTC)
    common = asset_results(db, content, use, now)
    complaints = open_complaints(db, video, content)
    common["no_open_complaint"] = _check(
        complaints == 0, f"{complaints} open or upheld copyright complaint(s)"
    )

    best_lic: Licence | None = None
    best: dict[str, dict[str, object]] = {}
    for lic in candidate_licences(db, video):
        results = {**evaluate_licence(lic, video, use, now), **common}
        failures = sum(not r["passed"] for r in results.values())
        if failures == 0:
            best_lic, best = lic, results
            break
        if best_lic is None or failures < sum(not r["passed"] for r in best.values()):
            best_lic, best = lic, results

    if best_lic is None:
        results = {
            "licence_exists": _check(
                False, "no licence on record for this creator, source or video"
            ),
            **common,
        }
        status = RightsStatus.BLOCKED
    else:
        results = {
            "licence_exists": _check(True, f"licence {best_lic.id} ({best_lic.reference})"),
            **best,
        }
        if all(r["passed"] for r in results.values()):
            status = RightsStatus.VERIFIED
        elif best_lic.status == RightsStatus.REVOKED:
            status = RightsStatus.REVOKED
        elif (
            best_lic.status == RightsStatus.EXPIRED
            or not results["within_validity_window"]["passed"]
        ):
            status = RightsStatus.EXPIRED
        else:
            status = RightsStatus.BLOCKED
    reasons = [f"{name}: {r['detail']}" for name, r in results.items() if not r["passed"]]
    decision = RightsDecision(status=status, licence=best_lic, results=results, reasons=reasons)
    if record:
        decision.check = RightsCheck(
            source_video_id=video.id,
            licence_id=best_lic.id if best_lic else None,
            content_id=content.id if content else None,
            publishing_job_id=publishing_job_id,
            context=context,
            platform=use.platform,
            territory=use.territory,
            status=status,
            results=results,
            reasons=reasons,
            engine_version=ENGINE_VERSION,
            checked_by_id=actor.id if actor else None,
        )
        db.add(decision.check)
        db.flush()
    return decision
