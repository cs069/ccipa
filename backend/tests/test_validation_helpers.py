from __future__ import annotations

import pytest

from app.core.files import FileValidationError, validate_evidence
from app.core.urls import UnsafeUrlError, validate_public_http_url
from app.services.storage import LocalStorage, StorageError


@pytest.mark.parametrize(
    "url",
    [
        "https://feeds.example.cn/a.xml",
        "http://example.com:8080/x?y=1",
        "https://8.8.8.8/feed",
    ],
)
def test_public_urls_accepted(url: str) -> None:
    assert validate_public_http_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "gopher://x.example.com",
        "http://localhost/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data",
        "http://router.local/",
        "http://intranet/",
        "https://a:b@example.com/",
        "http://example.com:99999/",
        "https:///x",
    ],
)
def test_unsafe_urls_rejected(url: str) -> None:
    with pytest.raises(UnsafeUrlError):
        validate_public_http_url(url)


def test_evidence_type_detected_from_content() -> None:
    assert validate_evidence(b"%PDF-1.4 ...", 1000).mime_type == "application/pdf"
    assert validate_evidence(b"\x89PNG\r\n\x1a\n....", 1000).mime_type == "image/png"
    assert validate_evidence("许可 granted".encode(), 1000).mime_type == "text/plain"
    with pytest.raises(FileValidationError):
        validate_evidence(b"<svg onload=alert(1)>\x00", 1000)
    with pytest.raises(FileValidationError):
        validate_evidence(b"%PDF-" + b"x" * 2000, 1000)


def test_local_storage_blocks_traversal(tmp_path) -> None:
    store = LocalStorage(str(tmp_path))
    store.put("licences/1/evidence/a.pdf", b"x", "application/pdf")
    assert store.get("licences/1/evidence/a.pdf") == b"x"
    for key in ("../escape", "/abs/path", "a/../../b", "a//b", ""):
        with pytest.raises(StorageError):
            store.put(key, b"x", "text/plain")
