from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.ai.content import DemoContentAI, _strict, _VerdictsSchema, set_content_ai
from app.ai.references import domain_score, validate
from app.ai.similarity import containment
from app.models import Content, FactCheckResult, MediaAsset, RightsCheck, Script, SourceVideo
from app.models.enums import (
    ContentStatus,
    FactCheckVerdict,
    RightsCheckContext,
    ScriptStatus,
    SourceVideoStatus,
    VideoFormat,
)
from app.production import scripting
from tests.content_helpers import (
    TRANSLATION,
    FakeContentAI,
    make_media_file,
    ok_fetcher,
    selected_video,
)
from tests.discovery_helpers import fetcher_for


@pytest.fixture
def ai():
    fake = FakeContentAI()
    set_content_ai(fake)
    yield fake
    set_content_ai(None)


def _uploaded(db, video, tmp_path):
    from app.production.media import store_media_file

    store_media_file(db, video, make_media_file(str(tmp_path / "in.mp4")), "test", "in.mp4")
    db.commit()


def _prepared(db, ai, tmp_path, **licence):
    video = selected_video(db, **licence)
    _uploaded(db, video, tmp_path)
    scripting.stage_prepare(db, ai, ok_fetcher())
    return db.scalars(select(Content)).one()


# ---------------------------------------------------------------- unit helpers


def test_similarity_detects_copied_text():
    assert containment(TRANSLATION, TRANSLATION) == 1.0
    assert (
        containment("A completely different explanation of colour in our atmosphere.", TRANSLATION)
        == 0.0
    )


def test_domain_scores():
    assert domain_score("https://science.nasa.gov/x") >= 0.95
    assert domain_score("https://www.cam.ac.uk/x") >= 0.9
    assert domain_score("https://randomblog.example/x") < 0.6


def test_reference_validation_downgrades_unreachable_support():
    from app.ai.content import ClaimVerdict

    v = [
        ClaimVerdict(
            "c", FactCheckVerdict.SUPPORTED, 0.9, "x", [{"url": "https://science.nasa.gov/missing"}]
        )
    ]
    report = validate(v, fetcher_for(lambda r: httpx.Response(404)))
    assert v[0].verdict == FactCheckVerdict.UNCERTAIN and report.downgraded == 1
    assert v[0].references[0]["reachable"] is False

    v = [
        ClaimVerdict(
            "c", FactCheckVerdict.SUPPORTED, 0.9, "x", [{"url": "https://randomblog.example/post"}]
        )
    ]
    validate(v, fetcher_for(lambda r: httpx.Response(200)))
    assert v[0].verdict == FactCheckVerdict.UNCERTAIN  # reachable but unreliable publisher

    v = [ClaimVerdict("c", FactCheckVerdict.SUPPORTED, 0.9, "x", [{"url": "javascript:alert(1)"}])]
    validate(v, None)
    assert v[0].verdict == FactCheckVerdict.UNCERTAIN


def test_reference_validation_blocks_private_hosts():
    from app.ai.content import ClaimVerdict

    v = [
        ClaimVerdict(
            "c", FactCheckVerdict.SUPPORTED, 0.9, "x", [{"url": "https://localhost.nasa.gov/x"}]
        )
    ]
    from app.discovery.http import SafeFetcher

    validate(
        v,
        SafeFetcher(
            transport=httpx.MockTransport(lambda r: httpx.Response(200)),
            resolver=lambda h, p: ["127.0.0.1"],
        ),
    )
    assert v[0].verdict == FactCheckVerdict.UNCERTAIN
    assert "error" in v[0].references[0]


def test_strict_schema_is_openai_compatible():
    schema = _strict("verdicts", _VerdictsSchema)["schema"]

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)


# ---------------------------------------------------------------- prepare stage


def test_prepare_creates_content_scripts_and_rights_check(db, ai, tmp_path):
    content = _prepared(db, ai, tmp_path)
    video = db.get(SourceVideo, content.source_video_id)
    assert video.status == SourceVideoStatus.IN_PRODUCTION
    assert content.status == ContentStatus.FACT_CHECKING
    assert content.attribution_text == "Original by 科学实验室"
    assert content.source_transcript_zh and ai.transcribed  # real audio chunks transcribed
    assert content.topic == "Why the sky is blue"
    scripts = db.scalars(select(Script)).all()
    assert {s.format for s in scripts} == {VideoFormat.SHORT, VideoFormat.LONG}
    assert all(s.status == ScriptStatus.DRAFT and s.source_similarity < 0.2 for s in scripts)
    assert all(s.description.endswith("Original by 科学实验室") for s in scripts)
    # Questionable source claims are passed to the writer as claims to avoid.
    assert "The sky is blue because it reflects the ocean." in ai.briefs[0].avoid_claims
    checks = db.scalars(
        select(RightsCheck).where(RightsCheck.context == RightsCheckContext.PRE_PRODUCTION)
    ).all()
    assert checks and all(c.status.value == "VERIFIED" for c in checks)
    assert db.scalars(select(MediaAsset)).one().origin == "source"


def test_prepare_blocks_when_translation_not_licensed(db, ai, tmp_path):
    video = selected_video(db, allow_translation=False)
    scripting.stage_prepare(db, ai, ok_fetcher())
    db.refresh(video)
    assert video.status == SourceVideoStatus.RIGHTS_BLOCKED
    assert "translation" in video.status_reason
    assert db.scalars(select(Content)).first() is None


def test_prepare_blocks_if_licence_expired_after_creation(db, ai, tmp_path):
    video = selected_video(db)
    scripting.start_content(db, video)
    db.commit()
    from app.models import Licence

    lic = db.scalars(select(Licence)).one()
    lic.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    scripting.stage_prepare(db, ai, ok_fetcher())
    content = db.scalars(select(Content)).one()
    assert content.status == ContentStatus.BLOCKED
    assert not db.scalars(select(Script)).all()


def test_prepare_without_media_fails_with_upload_hint(db, ai):
    selected_video(db)
    scripting.stage_prepare(db, ai, ok_fetcher())
    content = db.scalars(select(Content)).one()
    assert content.status == ContentStatus.FAILED
    assert "upload" in content.status_reason


def test_prepare_downloads_partner_media_url(db, ai, tmp_path):
    video = selected_video(db)
    video.raw_metadata = {"feed": {"media_url": "https://cdn.example.cn/v.mp4"}}
    db.commit()
    data = open(make_media_file(str(tmp_path / "p.mp4")), "rb").read()
    seen = []

    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(200, content=data)

    scripting.stage_prepare(db, ai, fetcher_for(handler))
    assert "https://cdn.example.cn/v.mp4" in seen
    assert db.scalars(select(Content)).one().status == ContentStatus.FACT_CHECKING


def test_transient_ai_error_keeps_draft_for_retry(db, ai, tmp_path):
    ai.fail_understand = True
    video = selected_video(db)
    _uploaded(db, video, tmp_path)
    report = scripting.stage_prepare(db, ai, ok_fetcher())
    content = db.scalars(select(Content)).one()
    assert content.status == ContentStatus.DRAFT and report["errors"]
    ai.fail_understand = False
    scripting.stage_prepare(db, ai, ok_fetcher())
    db.refresh(content)
    assert content.status == ContentStatus.FACT_CHECKING
    assert len(ai.transcribed) == 1  # transcript kept, not redone


def test_script_regenerated_once_when_too_similar(db, ai, tmp_path):
    ai.copy_source = 1
    content = _prepared(db, ai, tmp_path)
    assert content.status == ContentStatus.FACT_CHECKING
    assert "different structure" in ai.briefs[1].style


def test_script_too_similar_twice_fails(db, ai, tmp_path):
    ai.copy_source = 2
    content = _prepared(db, ai, tmp_path)
    assert content.status == ContentStatus.FAILED
    assert "too similar" in content.status_reason


def test_prepare_skipped_without_ai_provider(db):
    set_content_ai(None)
    selected_video(db)
    assert scripting.stage_prepare(db)["skipped"]


# ---------------------------------------------------------------- fact check stage


def test_fact_check_passes_to_review(db, ai, tmp_path):
    content = _prepared(db, ai, tmp_path)
    scripting.stage_fact_check(db, ai, ok_fetcher())
    db.refresh(content)
    assert content.status == ContentStatus.AWAITING_REVIEW
    results = db.scalars(select(FactCheckResult)).all()
    assert len(results) == 4 and all(r.verdict == FactCheckVerdict.SUPPORTED for r in results)
    assert all(r.references[0]["reachable"] for r in results)


def test_fact_check_regenerates_then_fails(db, ai, tmp_path):
    content = _prepared(db, ai, tmp_path)
    ai.verdicts["Blue light scatters more than red light."] = FactCheckVerdict.MISLEADING
    scripting.stage_fact_check(db, ai, ok_fetcher())
    db.refresh(content)
    assert content.status == ContentStatus.FACT_CHECK_FAILED
    regen = [b for b in ai.briefs if "Blue light scatters more than red light." in b.avoid_claims]
    assert regen, "regeneration should avoid the failed claim"
    short = scripting.latest_script(db, content, VideoFormat.SHORT)
    assert short.version == 2 and "Fact-check failed" in short.review_notes


def test_fact_check_recovers_after_regeneration(db, ai, tmp_path):
    content = _prepared(db, ai, tmp_path)
    calls = {"n": 0}
    original = ai.fact_check

    def flaky(claims, topic):
        calls["n"] += 1
        out = original(claims, topic)
        if calls["n"] == 1:
            out[0].verdict = FactCheckVerdict.UNSUPPORTED
        return out

    ai.fact_check = flaky
    scripting.stage_fact_check(db, ai, ok_fetcher())
    db.refresh(content)
    assert content.status == ContentStatus.AWAITING_REVIEW


def test_unreachable_references_mean_uncertain_and_fail(db, ai, tmp_path):
    content = _prepared(db, ai, tmp_path)
    scripting.stage_fact_check(db, ai, ok_fetcher(404))
    db.refresh(content)
    # Nothing could be verified, so not enough supported claims.
    assert content.status == ContentStatus.FACT_CHECK_FAILED
    assert all(r.verdict == FactCheckVerdict.UNCERTAIN for r in db.scalars(select(FactCheckResult)))


def test_auto_approve_when_review_disabled(db, ai, tmp_path, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "require_script_review", False)
    content = _prepared(db, ai, tmp_path)
    scripting.stage_fact_check(db, ai, ok_fetcher())
    db.refresh(content)
    assert content.status == ContentStatus.NARRATION
    assert all(
        s.status == ScriptStatus.APPROVED
        for s in db.scalars(select(Script).where(Script.status != ScriptStatus.SUPERSEDED))
    )


def test_demo_ai_marks_content_demo(db, tmp_path):
    video = selected_video(db)
    demo = DemoContentAI()
    scripting.stage_prepare(db, demo)
    scripting.stage_fact_check(db, demo)
    content = db.scalars(select(Content)).one()
    assert content.is_demo and content.status == ContentStatus.AWAITING_REVIEW
    assert video.id == content.source_video_id


# ---------------------------------------------------------------- API


def _reviewable(db, ai, tmp_path):
    content = _prepared(db, ai, tmp_path)
    scripting.stage_fact_check(db, ai, ok_fetcher())
    db.refresh(content)
    return content


def test_api_review_flow(client, db, ai, tmp_path, editor_headers, viewer_headers):
    content = _reviewable(db, ai, tmp_path)
    r = client.get(f"/api/v1/content/{content.id}", headers=viewer_headers)
    assert r.status_code == 200
    body = r.json()
    assert len(body["scripts"]) == 2 and len(body["fact_checks"]) == 4
    short, long_ = sorted(body["scripts"], key=lambda s: s["format"] != "short")
    assert (
        client.post(
            f"/api/v1/scripts/{short['id']}/approve", json={}, headers=viewer_headers
        ).status_code
        == 403
    )
    r = client.post(
        f"/api/v1/scripts/{short['id']}/approve", json={"notes": "good"}, headers=editor_headers
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    r = client.post(f"/api/v1/scripts/{long_['id']}/approve", json={}, headers=editor_headers)
    assert r.status_code == 200
    r = client.get(f"/api/v1/content/{content.id}", headers=viewer_headers)
    assert r.json()["status"] == "narration"
    assert (
        client.get("/api/v1/content?status=narration", headers=viewer_headers).json()["total"] == 1
    )


def test_api_edit_requires_refactcheck(client, db, ai, tmp_path, editor_headers):
    content = _reviewable(db, ai, tmp_path)
    short = scripting.latest_script(db, content, VideoFormat.SHORT)
    r = client.patch(
        f"/api/v1/scripts/{short.id}", json={"title": "A better title"}, headers=editor_headers
    )
    assert r.status_code == 201 and r.json()["version"] == short.version + 1
    new_id = r.json()["id"]
    r = client.post(f"/api/v1/scripts/{new_id}/approve", json={}, headers=editor_headers)
    assert r.status_code == 409 and "not been fact-checked" in r.json()["error"]["message"]
    db.expire_all()
    assert db.get(Content, content.id).status == ContentStatus.FACT_CHECKING
    # copying the source wording is refused
    r = client.patch(
        f"/api/v1/scripts/{new_id}",
        json={"scenes": [{"narration": TRANSLATION, "visual": "x"}]},
        headers=editor_headers,
    )
    assert r.status_code == 409 and "too similar" in r.json()["error"]["message"]


def test_api_failed_claims_need_admin_override(
    client, db, ai, tmp_path, editor_headers, admin_headers
):
    content = _reviewable(db, ai, tmp_path)
    short = scripting.latest_script(db, content, VideoFormat.SHORT)
    r0 = db.scalars(select(FactCheckResult).where(FactCheckResult.script_id == short.id)).first()
    r0.verdict = FactCheckVerdict.UNSUPPORTED
    db.commit()
    url = f"/api/v1/scripts/{short.id}/approve"
    assert client.post(url, json={}, headers=editor_headers).status_code == 409
    r = client.post(
        url, json={"override_reason": "Verified manually with textbook"}, headers=editor_headers
    )
    assert r.status_code == 409 and "admin" in r.json()["error"]["message"]
    r = client.post(
        url, json={"override_reason": "Verified manually with textbook"}, headers=admin_headers
    )
    assert r.status_code == 200
    db.expire_all()
    assert db.get(FactCheckResult, r0.id).overridden_by_id is not None


def test_api_reject_returns_to_draft_and_rewrites(client, db, ai, tmp_path, editor_headers):
    content = _reviewable(db, ai, tmp_path)
    long_ = scripting.latest_script(db, content, VideoFormat.LONG)
    r = client.post(
        f"/api/v1/scripts/{long_.id}/reject", json={"notes": "too dry"}, headers=editor_headers
    )
    assert r.status_code == 200
    db.expire_all()
    assert db.get(Content, content.id).status == ContentStatus.DRAFT
    scripting.stage_prepare(db, ai, ok_fetcher())
    db.expire_all()
    assert scripting.latest_script(db, db.get(Content, content.id), VideoFormat.LONG).version == 2


def test_api_media_upload_and_validation(client, db, editor_headers, tmp_path):
    video = selected_video(db)
    path = make_media_file(str(tmp_path / "up.mp4"))
    with open(path, "rb") as fh:
        r = client.post(
            f"/api/v1/source-videos/{video.id}/media",
            headers=editor_headers,
            files={"file": ("clip.mp4", fh, "video/mp4")},
        )
    assert r.status_code == 200, r.text
    assert r.json()["duration_seconds"] > 1
    r = client.post(
        f"/api/v1/source-videos/{video.id}/media",
        headers=editor_headers,
        files={"file": ("x.mp4", b"not a video at all", "video/mp4")},
    )
    assert r.status_code == 422


def test_api_run_stage_and_create(client, db, ai, tmp_path, admin_headers, editor_headers):
    video = selected_video(db)
    r = client.post(f"/api/v1/source-videos/{video.id}/content", headers=editor_headers)
    assert r.status_code == 201
    r = client.post("/api/v1/production/run/prepare", headers=admin_headers)
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert client.post("/api/v1/production/run/prepare", headers=editor_headers).status_code == 403


def test_schedule_includes_production_stages():
    from app.tasks.celery_app import celery_app

    tasks = {e["task"] for e in celery_app.conf.beat_schedule.values()}
    assert {"ccipa.production.prepare", "ccipa.production.fact_check"} <= tasks
