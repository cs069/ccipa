"""URL validation for user-supplied source URLs.

Rejects non-HTTP schemes, embedded credentials and hosts that point at the
local network. A DNS-resolution check is repeated at fetch time (Phase 3),
because a public hostname can later resolve to a private address.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain", "metadata.google.internal"}
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


class UnsafeUrlError(ValueError):
    pass


def validate_public_http_url(url: str, *, max_length: int = 2048) -> str:
    url = url.strip()
    if len(url) > max_length:
        raise UnsafeUrlError(f"URL must be at most {max_length} characters")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeUrlError("URL must use http or https")
    if parts.username or parts.password:
        raise UnsafeUrlError("URL must not contain credentials")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeUrlError("URL must include a host")
    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeUrlError("URL host is not allowed")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host:
            raise UnsafeUrlError("URL host must be a fully-qualified domain name") from None
    else:
        if not ip.is_global:
            raise UnsafeUrlError("URL must not point to a private or reserved address")
    try:
        _ = parts.port
    except ValueError as exc:
        raise UnsafeUrlError("URL port is invalid") from exc
    return url
