"""06:00 stage: scan every active, scannable source and store newly seen videos."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.discovery.connectors import fetch_source
from app.discovery.http import FetchError, SafeFetcher
from app.models import Source
from app.models.enums import SourceType, SourceVideoStatus
from app.services import audit, source_videos

log = logging.getLogger(__name__)


@dataclass
class ScanReport:
    source_id: int
    status: str  # ok | not_modified | error | skipped
    new: int = 0
    duplicates: int = 0
    already_known: int = 0
    skipped_items: list[str] = field(default_factory=list)
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        d = asdict(self)
        d["skipped_items"] = d["skipped_items"][:20]
        return d


def scan_source(db: Session, source: Source, fetcher: SafeFetcher | None = None) -> ScanReport:
    """Scan one source. Commits its own transaction so one bad feed never affects others."""
    now = datetime.now(UTC)
    if not source.is_active or source.source_type == SourceType.MANUAL:
        return ScanReport(source.id, "skipped", error="inactive or manual source")
    fetcher = fetcher or SafeFetcher()
    try:
        result = fetch_source(source, fetcher)
    except FetchError as exc:
        source.last_scanned_at = now
        source.last_scan_status = "error"
        source.last_scan_error = str(exc)[:2000]
        source.consecutive_failures += 1
        report = ScanReport(source.id, "error", error=str(exc)[:500])
        audit.record(
            db,
            "source.scan_failed",
            entity_type="source",
            entity_id=source.id,
            details={
                **report.as_dict(),
                "permanent": exc.permanent,
                "consecutive_failures": source.consecutive_failures,
            },
        )
        db.commit()
        log.warning(
            "scan failed", extra={"extra_fields": {"source_id": source.id, "error": str(exc)}}
        )
        return report

    source.last_scanned_at = now
    source.last_scan_error = None
    source.consecutive_failures = 0
    if result.fetch.etag or result.fetch.last_modified:
        source.http_etag = (result.fetch.etag or "")[:512] or None
        source.http_last_modified = (result.fetch.last_modified or "")[:128] or None
    if result.outcome is None:
        source.last_scan_status = "not_modified"
        db.commit()
        return ScanReport(source.id, "not_modified")

    report = ScanReport(source.id, "ok", skipped_items=list(result.outcome.skipped))
    language = (source.config or {}).get("language", "zh")
    seen_in_batch: set[str] = set()
    for item in result.outcome.items:
        if item.external_id in seen_in_batch or source_videos.exists(
            db, source.id, item.external_id
        ):
            report.already_known += 1
            continue
        seen_in_batch.add(item.external_id)
        video = source_videos.ingest(
            db,
            source,
            {
                "external_id": item.external_id,
                "url": item.url,
                "title_original": item.title,
                "description_original": item.description,
                "language": language,
                "duration_seconds": item.duration_seconds,
                "published_at": item.published_at,
                "thumbnail_url": item.thumbnail_url,
                "raw_metadata": {"feed": item.extra} if item.extra else {},
            },
            origin=source.source_type.value,
        )
        if video.status == SourceVideoStatus.DUPLICATE:
            report.duplicates += 1
        else:
            report.new += 1
    source.last_scan_status = "ok"
    audit.record(
        db, "source.scanned", entity_type="source", entity_id=source.id, details=report.as_dict()
    )
    db.commit()
    return report


def scan_all(db: Session, fetcher: SafeFetcher | None = None) -> list[ScanReport]:
    fetcher = fetcher or SafeFetcher()
    ids = db.scalars(
        select(Source.id)
        .where(Source.is_active.is_(True), Source.source_type != SourceType.MANUAL)
        .order_by(Source.id)
    ).all()
    reports = []
    for source_id in ids:
        source = db.get(Source, source_id)
        if source is None:
            continue
        try:
            reports.append(scan_source(db, source, fetcher))
        except Exception:  # never let one source stop the daily run
            db.rollback()
            log.exception("unexpected scan error", extra={"extra_fields": {"source_id": source_id}})
            reports.append(ScanReport(source_id, "error", error="unexpected error; see logs"))
    return reports
