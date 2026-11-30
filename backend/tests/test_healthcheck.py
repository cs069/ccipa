"""The container health probe must send a Host header that TrustedHost accepts."""

from __future__ import annotations

import urllib.error

import pytest

from app import healthcheck


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", "localhost"),
        ("*", "localhost"),
        ("ccipa.example.com", "ccipa.example.com"),
        ("ccipa.example.com,www.example.com", "ccipa.example.com"),
        ('["ccipa.example.com", "b.example.com"]', "ccipa.example.com"),
        ("*.example.com", "health.example.com"),
        ("*, a.example", "a.example"),
    ],
)
def test_probe_host(value: str, expected: str) -> None:
    assert healthcheck.probe_host(value) == expected


class _Resp:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def test_main_sends_trusted_host(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}

    def fake_urlopen(request, timeout):  # noqa: ANN001
        seen["url"] = request.full_url
        seen["host"] = request.get_header("Host")
        return _Resp(200)

    monkeypatch.setenv("TRUSTED_HOSTS", "ccipa.example.com")
    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", fake_urlopen)
    assert healthcheck.main() == 0
    assert seen == {"url": "http://127.0.0.1:8000/health/ready", "host": "ccipa.example.com"}


def test_main_reports_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(request, timeout):  # noqa: ANN001
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", down)
    assert healthcheck.main() == 1
    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", lambda r, timeout: _Resp(503))
    assert healthcheck.main() == 1
