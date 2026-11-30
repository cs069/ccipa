from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import create_creator, create_source


@pytest.fixture
def creator(client: TestClient, editor_headers) -> dict:
    return create_creator(client, editor_headers)


def test_rss_source_registration(client: TestClient, editor_headers, creator) -> None:
    src = create_source(client, editor_headers, creator["id"], default_category="space_astronomy")
    assert src["source_type"] == "rss"
    assert src["config"] == {"language": "zh", "max_items": 50}
    assert src["default_category"] == "space_astronomy"
    assert src["is_active"] is True and src["last_scanned_at"] is None


def test_creator_api_source_with_env_credentials(
    client: TestClient, editor_headers, creator
) -> None:
    src = create_source(
        client,
        editor_headers,
        creator["id"],
        source_type="creator_api",
        url="https://api.sciencelab.example.cn/v1/videos",
        config={
            "auth": "bearer",
            "credentials_env_var": "CCIPA_SOURCE_LAB",
            "items_path": "data.items",
            "field_map": {"external_id": "vid", "title": "name"},
        },
    )
    assert src["config"]["credentials_env_var"] == "CCIPA_SOURCE_LAB"


def test_partner_feed_without_creator(client: TestClient, editor_headers) -> None:
    src = create_source(
        client,
        editor_headers,
        None,
        source_type="partner_feed",
        url="https://partner.example.com/feed.json",
        config={"partner_name": "Licensed Partner"},
    )
    assert src["creator_id"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"creator_id": None},  # rss needs a creator
        {"url": "ftp://feeds.example.cn/x"},
        {"url": "http://localhost/feed"},
        {"url": "http://10.0.0.5/feed"},
        {"url": "https://user:pass@feeds.example.cn/x"},
        {"config": {"token": "abc"}},  # unknown keys (and no inline secrets)
        {"source_type": "creator_api", "config": {"auth": "bearer"}},  # missing env var
        {
            "source_type": "creator_api",
            "config": {"auth": "bearer", "credentials_env_var": "SECRET_KEY"},
        },  # not allowed env var
        {"source_type": "creator_api", "config": {"field_map": {"evil": "x"}}},
        {"scan_interval_minutes": 5},
        {"source_type": "scraper"},
    ],
)
def test_invalid_sources_rejected(client: TestClient, editor_headers, creator, overrides) -> None:
    body = {
        "creator_id": creator["id"],
        "name": "S",
        "source_type": "rss",
        "url": "https://feeds.example.cn/x.xml",
        **overrides,
    }
    resp = client.post("/api/v1/sources", json=body, headers=editor_headers)
    assert resp.status_code == 422, (overrides, resp.text)


def test_duplicate_source_url_rejected(client: TestClient, editor_headers, creator) -> None:
    create_source(client, editor_headers, creator["id"])
    resp = client.post(
        "/api/v1/sources",
        headers=editor_headers,
        json={
            "creator_id": creator["id"],
            "name": "Again",
            "source_type": "rss",
            "url": "https://feeds.sciencelab.example.cn/videos.xml",
        },
    )
    assert resp.status_code == 409


def test_unknown_creator_rejected(client: TestClient, editor_headers) -> None:
    resp = client.post(
        "/api/v1/sources",
        headers=editor_headers,
        json={
            "creator_id": 999,
            "name": "S",
            "source_type": "rss",
            "url": "https://f.example.cn/x",
        },
    )
    assert resp.status_code == 404


def test_rights_manager_and_viewer_cannot_manage_sources(
    client: TestClient, editor_headers, rights_headers, viewer_headers, creator
) -> None:
    body = {
        "creator_id": creator["id"],
        "name": "S",
        "source_type": "rss",
        "url": "https://f.example.cn/x",
    }
    for headers in (rights_headers, viewer_headers):
        assert client.post("/api/v1/sources", json=body, headers=headers).status_code == 403
        assert client.get("/api/v1/sources", headers=headers).status_code == 200


def test_update_source_config_validated(client: TestClient, editor_headers, creator) -> None:
    src = create_source(client, editor_headers, creator["id"])
    ok = client.patch(
        f"/api/v1/sources/{src['id']}",
        headers=editor_headers,
        json={"config": {"max_items": 10}, "scan_interval_minutes": 60},
    )
    assert ok.status_code == 200
    assert ok.json()["config"]["max_items"] == 10 and ok.json()["scan_interval_minutes"] == 60
    bad = client.patch(
        f"/api/v1/sources/{src['id']}", headers=editor_headers, json={"config": {"max_items": 1000}}
    )
    assert bad.status_code == 422


def test_filter_sources(client: TestClient, editor_headers, creator) -> None:
    create_source(client, editor_headers, creator["id"])
    create_source(
        client,
        editor_headers,
        None,
        source_type="partner_feed",
        url="https://partner.example.com/feed.json",
    )
    r = client.get("/api/v1/sources?source_type=partner_feed", headers=editor_headers).json()
    assert r["total"] == 1
    r = client.get(f"/api/v1/sources?creator_id={creator['id']}", headers=editor_headers).json()
    assert r["total"] == 1
