from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.discovery.fingerprint import content_fingerprint, durations_match, normalise_title
from tests.conftest import create_creator, create_source


@pytest.fixture
def source(client: TestClient, editor_headers) -> dict:
    creator = create_creator(client, editor_headers)
    return create_source(
        client,
        editor_headers,
        creator["id"],
        source_type="manual",
        url="https://space.bilibili.example.cn/sciencelab",
        default_category="everyday_phenomena",
    )


def _video(source_id: int, **overrides) -> dict:
    return {
        "source_id": source_id,
        "external_id": "BV1xx411c7mD",
        "url": "https://www.bilibili.example.cn/video/BV1xx411c7mD",
        "title_original": "为什么天空是蓝色的？瑞利散射详解",
        "duration_seconds": 312,
        **overrides,
    }


def test_manual_registration(client: TestClient, editor_headers, source) -> None:
    resp = client.post("/api/v1/source-videos", json=_video(source["id"]), headers=editor_headers)
    assert resp.status_code == 201, resp.text
    v = resp.json()
    assert v["status"] == "discovered"
    assert v["category"] == "everyday_phenomena"  # inherited from the source
    assert v["content_fingerprint"] and v["duplicate_of_id"] is None


def test_same_external_id_rejected(client: TestClient, editor_headers, source) -> None:
    client.post("/api/v1/source-videos", json=_video(source["id"]), headers=editor_headers)
    resp = client.post("/api/v1/source-videos", json=_video(source["id"]), headers=editor_headers)
    assert resp.status_code == 409


def test_repost_flagged_as_duplicate(client: TestClient, editor_headers, source) -> None:
    first = client.post(
        "/api/v1/source-videos", json=_video(source["id"]), headers=editor_headers
    ).json()
    repost = _video(
        source["id"],
        external_id="BV9",
        url="https://www.bilibili.example.cn/v/BV9",
        title_original="【转载】为什么天空是蓝色的? 瑞利散射详解 (高清)",
        duration_seconds=313,
    )
    v = client.post("/api/v1/source-videos", json=repost, headers=editor_headers).json()
    assert v["status"] == "duplicate" and v["duplicate_of_id"] == first["id"]


def test_inactive_source_rejects_registration(client: TestClient, editor_headers, source) -> None:
    client.patch(
        f"/api/v1/sources/{source['id']}", json={"is_active": False}, headers=editor_headers
    )
    resp = client.post("/api/v1/source-videos", json=_video(source["id"]), headers=editor_headers)
    assert resp.status_code == 400


def test_viewer_cannot_register(client: TestClient, viewer_headers, source) -> None:
    resp = client.post("/api/v1/source-videos", json=_video(source["id"]), headers=viewer_headers)
    assert resp.status_code == 403


def test_list_by_status(client: TestClient, editor_headers, source) -> None:
    client.post("/api/v1/source-videos", json=_video(source["id"]), headers=editor_headers)
    r = client.get("/api/v1/source-videos?status=discovered", headers=editor_headers).json()
    assert r["total"] == 1
    r = client.get("/api/v1/source-videos?status=duplicate", headers=editor_headers).json()
    assert r["total"] == 0


def test_fingerprint_normalisation() -> None:
    assert normalise_title("【科普】Why IS the Sky Blue?!") == "whyistheskyblue"
    assert content_fingerprint("ab") is None
    assert content_fingerprint("为什么天空是蓝色的") == content_fingerprint(
        "为什么天空是蓝色的 [4K]"
    )
    assert content_fingerprint("为什么天空是蓝色的") != content_fingerprint("为什么海是蓝色的")
    assert durations_match(312, 315) and not durations_match(300, 600)
    assert durations_match(None, 300)


def test_same_title_different_length_is_not_duplicate(
    client: TestClient, editor_headers, source
) -> None:
    client.post("/api/v1/source-videos", json=_video(source["id"]), headers=editor_headers)
    part2 = _video(
        source["id"],
        external_id="BV2",
        url="https://www.bilibili.example.cn/v/BV2",
        duration_seconds=900,
    )
    v = client.post("/api/v1/source-videos", json=part2, headers=editor_headers).json()
    assert v["status"] == "discovered"
