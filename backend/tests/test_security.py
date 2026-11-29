from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.crypto import DecryptionError, decrypt_str, encrypt_str


def test_security_headers(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in resp.headers
    assert len(resp.headers["x-request-id"]) == 32


def test_readiness_checks_database(client: TestClient) -> None:
    resp = client.get("/health/ready")
    assert resp.status_code == 200 and resp.json()["database"] == "up"


def test_login_rate_limited(client: TestClient) -> None:
    limit = get_settings().login_rate_limit_per_minute
    codes = [
        client.post(
            "/api/v1/auth/login", data={"username": "x@example.com", "password": "x"}
        ).status_code
        for _ in range(limit + 1)
    ]
    assert codes[-1] == 429
    assert all(c == 401 for c in codes[:-1])


def test_body_size_limit(client: TestClient) -> None:
    big = "x" * (get_settings().max_request_body_bytes + 1)
    resp = client.post(
        "/api/v1/auth/refresh", content=big, headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == 413


def test_validation_errors_are_structured(client: TestClient) -> None:
    resp = client.post("/api/v1/auth/refresh", json={})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_production_rejects_insecure_defaults() -> None:
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            _env_file=None,
            secret_key="change-me-insecure-development-secret-key-0000",
            token_encryption_keys="x",
            trusted_hosts=["api.example.com"],
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            _env_file=None,
            secret_key="s" * 40,
            token_encryption_keys="",
            trusted_hosts=["api.example.com"],
        )
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            _env_file=None,
            secret_key="s" * 40,
            token_encryption_keys="x",
            trusted_hosts=["*"],
        )


def test_public_publishing_off_by_default() -> None:
    assert Settings(_env_file=None).allow_public_publishing is False


def test_encryption_round_trip_and_tamper_detection() -> None:
    token = encrypt_str("secret-value")
    assert token != "secret-value"
    assert decrypt_str(token) == "secret-value"
    with pytest.raises(DecryptionError):
        decrypt_str(token[:-4] + "AAAA")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("http://localhost:5173", ["http://localhost:5173"]),
        ("http://a.example, https://b.example", ["http://a.example", "https://b.example"]),
        ('["http://a.example","https://b.example"]', ["http://a.example", "https://b.example"]),
    ],
)
def test_list_settings_parse_from_environment(monkeypatch, raw, expected) -> None:
    monkeypatch.setenv("CORS_ORIGINS", raw)
    monkeypatch.setenv("TRUSTED_HOSTS", raw)
    s = Settings(_env_file=None)
    assert s.cors_origins == expected and s.trusted_hosts == expected


def test_example_env_file_loads(tmp_path) -> None:
    """The shipped .env.example must parse (regression: CORS_ORIGINS broke start-up)."""
    import pathlib

    example = pathlib.Path(__file__).resolve().parents[2] / ".env.example"
    s = Settings(_env_file=str(example))
    assert s.cors_origins == ["http://localhost:5173"] and s.trusted_hosts == ["*"]
