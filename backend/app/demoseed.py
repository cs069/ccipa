"""Sample data for a local trial: ``python -m app.cli demo-seed``.

Walks one made-up video through the whole pipeline using the real API in-process (so every
rights check, fact-check gate, audit entry and state transition runs exactly as it would for a
person clicking through the dashboard):

  creator -> source -> source video -> verified licence (demo evidence) -> discovery analysis,
  rights check and selection -> script + fact-check -> approval -> narration and renders ->
  sandbox publishing -> analytics.

It runs only with AI_PROVIDER=demo and PUBLISHING_MODE=sandbox outside production, so no
external service is called and nothing can be uploaded anywhere. Everything it creates is
labelled DEMO. Running it again does nothing once the demo creator exists.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import session_scope
from app.core.security import create_token
from app.models import Creator, User
from app.models.enums import UserRole

DEMO_CREATOR = "Science Lab (DEMO)"


class DemoSeedError(RuntimeError):
    pass


def check_allowed() -> None:
    s = get_settings()
    if s.is_production:
        raise DemoSeedError("demo-seed is for local trials only")
    if s.ai_provider != "demo" or s.publishing_mode != "sandbox":
        raise DemoSeedError(
            "demo-seed needs AI_PROVIDER=demo and PUBLISHING_MODE=sandbox in backend/.env "
            "(so it never calls OpenAI or a real platform)"
        )


def _admin_token() -> str:
    with session_scope() as db:
        admin = db.scalars(
            select(User).where(User.role == UserRole.ADMIN, User.is_active.is_(True)).limit(1)
        ).first()
        if admin is None:
            raise DemoSeedError("create an administrator first (python -m app.cli ensure-admin)")
        token, _ = create_token(
            subject=str(admin.id),
            token_type="access",  # noqa: S106
            token_version=admin.token_version,
            role=admin.role.value,
        )
        return token


def already_seeded() -> bool:
    with session_scope() as db:
        return (
            db.scalars(select(Creator.id).where(Creator.name == DEMO_CREATOR)).first() is not None
        )


def seed(log: Callable[[str], None] = print) -> dict[str, Any]:
    """Create the demo data. Returns a short summary. Raises DemoSeedError if not allowed."""
    check_allowed()
    if already_seeded():
        log("Demo data already loaded; nothing to do.")
        return {"skipped": True}

    from fastapi.testclient import TestClient

    from app.main import create_app

    token = _admin_token()
    prefix = get_settings().api_v1_prefix
    with TestClient(create_app(), base_url="http://localhost") as client:
        client.headers["Authorization"] = f"Bearer {token}"

        def call(method: str, path: str, **kwargs: Any) -> Any:
            r = client.request(method, f"{prefix}{path}", **kwargs)
            if r.status_code >= 400:
                raise DemoSeedError(f"{method} {path} failed ({r.status_code}): {r.text[:300]}")
            return r.json() if r.content else None

        log("Creating a demo creator, source, video and verified licence")
        creator = call(
            "POST",
            "/creators",
            json={
                "name": DEMO_CREATOR,
                "name_zh": "科学实验室",
                "reliability_score": 0.8,
                "notes": "Made-up creator for the local trial. Not a real channel.",
            },
        )
        source = call(
            "POST",
            "/sources",
            json={
                "creator_id": creator["id"],
                "name": "Manual uploads (DEMO)",
                "source_type": "manual",
                "url": "https://example.com/demo-science-lab",
                "default_category": "everyday_phenomena",
                "reliability_score": 0.8,
            },
        )
        call(
            "POST",
            "/source-videos",
            json={
                "source_id": source["id"],
                "external_id": "DEMO-0001",
                "url": "https://example.com/demo-science-lab/videos/0001",
                "title_original": "为什么天空是蓝色的",
                "description_original": "瑞利散射的简单解释",
                "duration_seconds": 300,
            },
        )
        licence = call(
            "POST",
            "/licences",
            json={
                "creator_id": creator["id"],
                "reference": "DEMO-AGREEMENT-0001",
                "licence_type": "written_agreement",
                "valid_from": "2026-01-01T00:00:00Z",
                "expires_at": "2030-12-31T00:00:00Z",
                "allow_commercial_use": True,
                "allow_translation": True,
                "allow_editing": True,
                "allow_derivative_works": True,
                "allow_youtube": True,
                "allow_facebook": True,
                "territories_allowed": ["WORLDWIDE"],
                "attribution_required": True,
                "attribution_text": "Original by 科学实验室 (Science Lab) – DEMO",
            },
        )
        evidence = b"%PDF-1.4\n% DEMO ONLY - not a real agreement. Created by demo-seed.\n"
        call(
            "POST",
            f"/licences/{licence['id']}/evidence",
            files={"file": ("demo-agreement.pdf", evidence, "application/pdf")},
        )
        call("POST", f"/licences/{licence['id']}/verify")

        log("Running discovery: analysis, rights check and selection")
        call("POST", "/discovery/run/all")
        log("Writing the script and fact-checking it (demo AI, offline)")
        call("POST", "/production/run/prepare")
        call("POST", "/production/run/fact_check")

        items = call("GET", "/content")["items"]
        if not items:
            raise DemoSeedError("the demo video was not selected; see the Rights checks page")
        content_id = items[0]["id"]
        detail = call("GET", f"/content/{content_id}")
        for script in detail["scripts"]:
            if script["status"] == "draft":
                call("POST", f"/scripts/{script['id']}/approve", json={"notes": "demo-seed"})

        log("Rendering narration, videos, subtitles and thumbnails (about a minute)")
        call("POST", "/production/run/render")

        log("Publishing to the offline sandbox accounts and collecting analytics")
        call("POST", "/platform-accounts/sandbox")
        jobs = call("POST", f"/content/{content_id}/publish", json={})
        call("POST", "/publishing/run?include_future=true")
        call("POST", "/analytics/collect", json={})
        status = call("GET", f"/content/{content_id}")["status"]

    summary = {"skipped": False, "content_id": content_id, "jobs": len(jobs), "status": status}
    log(f"Demo data loaded: content #{content_id} is {status}, {len(jobs)} sandbox uploads.")
    return summary
