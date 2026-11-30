from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai.provider import AIError, parse_analysis, set_analysis_provider
from app.core.database import get_sessionmaker
from app.discovery.http import SafeFetcher
from app.tasks.locks import advisory_lock
from tests.discovery_helpers import (
    FakeAnalysis,
    add_licence,
    make_creator_source,
    public_resolver,
    rss,
)

FEED = rss([{"id": "BV1", "title": "为什么天空是蓝色的"}, {"id": "BV2", "title": "黑洞里面有什么"}])


@pytest.fixture
def mocked_network(monkeypatch):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=FEED))
    original = SafeFetcher.__init__

    def patched(self, **_kwargs):
        original(self, transport=transport, resolver=public_resolver)

    monkeypatch.setattr(SafeFetcher, "__init__", patched)
    fake = FakeAnalysis()
    set_analysis_provider(fake)
    yield
    set_analysis_provider(None)


def test_beat_schedule_matches_spec() -> None:
    from app.tasks.celery_app import celery_app

    assert celery_app.conf.timezone == "Asia/Kolkata"
    sched = {e["task"]: e["schedule"] for e in celery_app.conf.beat_schedule.values()}
    assert sched["ccipa.discovery.scan"].hour == {6} and sched["ccipa.discovery.scan"].minute == {0}
    assert sched["ccipa.discovery.analyse"].hour == {7}
    assert sched["ccipa.discovery.rights_and_select"].hour == {8}


def test_tasks_are_registered_and_run(db: Session, mocked_network) -> None:
    import app.tasks.discovery as tasks

    creator, _ = make_creator_source(db)
    add_licence(db, creator)
    assert tasks.scan_task.run()["new"] == 2
    assert tasks.analyse_task.run()["analysed"] == 2
    result = tasks.rights_and_select_task.run()
    assert result["precheck"]["eligible"] == 2 and len(result["selection"]["selected_ids"]) == 2


def test_advisory_lock_prevents_concurrent_stage(db: Session) -> None:
    other = get_sessionmaker()()
    try:
        with advisory_lock(db, "discovery.scan") as first:
            with advisory_lock(other, "discovery.scan") as second:
                assert first is True and second is False
        with advisory_lock(other, "discovery.scan") as again:
            assert again is True
    finally:
        other.close()


def test_scan_endpoint_and_run_all(
    client: TestClient, db: Session, admin_headers, editor_headers, viewer_headers, mocked_network
) -> None:
    creator, source = make_creator_source(db)
    add_licence(db, creator)
    assert (
        client.post(f"/api/v1/sources/{source.id}/scan", headers=viewer_headers).status_code == 403
    )
    resp = client.post(f"/api/v1/sources/{source.id}/scan", headers=editor_headers)
    assert resp.status_code == 200 and resp.json()["new"] == 2
    # Running stages is an admin action.
    assert client.post("/api/v1/discovery/run/all", headers=editor_headers).status_code == 403
    resp = client.post("/api/v1/discovery/run/all", headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["analyse"]["analysed"] == 2
    assert len(body["rights_and_selection"]["selection"]["selected_ids"]) == 2
    today = client.get("/api/v1/discovery/today", headers=viewer_headers).json()
    assert today["timezone"] == "Asia/Kolkata" and today["limit"] == 5
    assert [v["title_en"] for v in today["selected"]] == [
        "Why is the sky blue?",
        "What happens inside a black hole",
    ]
    assert today["status_counts"]["selected"] == 2


def test_unknown_stage_rejected(client: TestClient, admin_headers) -> None:
    assert client.post("/api/v1/discovery/run/publish", headers=admin_headers).status_code == 422


def test_cli_discover(db: Session, mocked_network, capsys) -> None:
    from app.cli import main

    make_creator_source(db)
    assert main(["discover", "--stage", "scan"]) == 0
    assert json.loads(capsys.readouterr().out)["new"] == 2


def test_parse_analysis_validates_ai_output() -> None:
    good = json.dumps(
        {
            "title_en": "Why is the sky blue?",
            "description_en": None,
            "category": "everyday_phenomena",
            "educational_score": 0.9,
            "flags": ["needs_fact_check", "made_up_flag"],
            "rationale": "ok",
        }
    )
    result = parse_analysis(good, "m")
    assert result.category.value == "everyday_phenomena" and result.flags == ["needs_fact_check"]
    for bad in (
        "not json",
        json.dumps(
            {
                "title_en": "x",
                "category": "gossip",
                "educational_score": 2,
                "flags": [],
                "rationale": "",
            }
        ),
    ):
        with pytest.raises(AIError):
            parse_analysis(bad, "m")


def test_openai_provider_requires_explicit_configuration(monkeypatch) -> None:
    from app.ai.provider import OpenAIProvider
    from app.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", None)
    with pytest.raises(AIError):
        OpenAIProvider()
