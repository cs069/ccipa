"""The daily discovery pipeline, stage by stage. Each stage is idempotent."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.ai.provider import AnalysisProvider
from app.discovery.analysis import analyse_pending
from app.discovery.eligibility import precheck_all
from app.discovery.http import SafeFetcher
from app.discovery.scanner import scan_all
from app.discovery.selection import select_daily


def stage_scan(db: Session, fetcher: SafeFetcher | None = None) -> dict[str, Any]:
    reports = scan_all(db, fetcher)
    return {
        "sources": len(reports),
        "new": sum(r.new for r in reports),
        "duplicates": sum(r.duplicates for r in reports),
        "errors": [r.as_dict() for r in reports if r.status == "error"],
    }


def stage_analyse(db: Session, provider: AnalysisProvider | None = None) -> dict[str, Any]:
    return analyse_pending(db, provider).__dict__


def stage_rights_and_select(db: Session) -> dict[str, Any]:
    pre = precheck_all(db)
    sel = select_daily(db)
    return {"precheck": pre.__dict__, "selection": sel.__dict__}


def run_all(
    db: Session, fetcher: SafeFetcher | None = None, provider: AnalysisProvider | None = None
) -> dict[str, Any]:
    return {
        "scan": stage_scan(db, fetcher),
        "analyse": stage_analyse(db, provider),
        "rights_and_selection": stage_rights_and_select(db),
    }
