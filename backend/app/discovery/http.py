"""Safe HTTP fetching for authorised feeds.

Protections:
* only http(s) URLs to public hosts (`validate_public_http_url`), re-checked on every redirect;
* the hostname is resolved before each request and refused if *any* address is not globally
  routable (blocks DNS names that point at localhost, the LAN or cloud metadata services);
* bounded redirects, connect/read timeouts and a hard cap on the response size;
* conditional GET (ETag / Last-Modified) so unchanged feeds cost one cheap request.

This fetcher never logs in, solves CAPTCHAs or works around access controls: a 401/403/429
from a source is reported as an error and the source is left for a person to review.

Residual risk: a hostname could re-resolve to a private address between our check and the
connection (DNS rebinding). Deployments should additionally block egress to private ranges
at the firewall (see docs/DEPLOYMENT.md, Phase 10).
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.config import get_settings
from app.core.urls import UnsafeUrlError, validate_public_http_url

Resolver = Callable[[str, int], list[str]]


class FetchError(Exception):
    """A fetch failed. `permanent` errors (4xx, policy) should not be hammered with retries."""

    def __init__(self, message: str, *, permanent: bool = False, status: int | None = None):
        super().__init__(message)
        self.permanent = permanent
        self.status = status


@dataclass
class FetchResult:
    url: str
    status: int
    body: bytes = b""
    etag: str | None = None
    last_modified: str | None = None
    content_type: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def not_modified(self) -> bool:
        return self.status == 304


def system_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"Cannot resolve host {host!r}") from exc
    return sorted({info[4][0] for info in infos})


class SafeFetcher:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        resolver: Resolver | None = None,
    ) -> None:
        settings = get_settings()
        self.timeout = settings.feed_fetch_timeout_seconds
        self.max_bytes = settings.feed_max_bytes
        self.max_redirects = settings.feed_max_redirects
        self.user_agent = settings.feed_user_agent
        self.transport = transport
        self.resolver = resolver or system_resolver

    def _check_target(self, url: str) -> None:
        try:
            validate_public_http_url(url)
        except UnsafeUrlError as exc:
            raise FetchError(f"Refusing to fetch {url!r}: {exc}", permanent=True) from exc
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "https" else 80)
        addresses = self.resolver(host, port)
        if not addresses:
            raise FetchError(f"Host {host!r} has no addresses")
        for addr in addresses:
            if not ipaddress.ip_address(addr.split("%")[0]).is_global:
                raise FetchError(
                    f"Refusing to fetch {url!r}: host resolves to non-public address {addr}",
                    permanent=True,
                )

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> FetchResult:
        req_headers = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"}
        req_headers.update(headers or {})
        if etag:
            req_headers["If-None-Match"] = etag
        if last_modified:
            req_headers["If-Modified-Since"] = last_modified

        timeout = httpx.Timeout(self.timeout, connect=min(self.timeout, 10.0))
        with httpx.Client(
            transport=self.transport, timeout=timeout, follow_redirects=False, trust_env=False
        ) as client:
            current = url
            for _hop in range(self.max_redirects + 1):
                self._check_target(current)
                try:
                    with client.stream("GET", current, headers=req_headers) as resp:
                        if resp.status_code == 304:
                            return FetchResult(
                                url=current, status=304, etag=etag, last_modified=last_modified
                            )
                        if resp.status_code in (301, 302, 303, 307, 308):
                            location = resp.headers.get("location")
                            if not location:
                                raise FetchError("Redirect without a Location header")
                            current = urljoin(current, location)
                            continue
                        if resp.status_code == 304:
                            return FetchResult(
                                url=current, status=304, etag=etag, last_modified=last_modified
                            )
                        if resp.status_code >= 400:
                            raise FetchError(
                                f"HTTP {resp.status_code} from {current}",
                                permanent=resp.status_code in (400, 401, 403, 404, 410, 451),
                                status=resp.status_code,
                            )
                        body = self._read_capped(resp)
                        return FetchResult(
                            url=current,
                            status=resp.status_code,
                            body=body,
                            etag=resp.headers.get("etag"),
                            last_modified=resp.headers.get("last-modified"),
                            content_type=resp.headers.get("content-type", ""),
                            headers=dict(resp.headers),
                        )
                except httpx.TimeoutException as exc:
                    raise FetchError(f"Timed out fetching {current}") from exc
                except httpx.HTTPError as exc:
                    raise FetchError(f"Network error fetching {current}: {exc}") from exc
            raise FetchError(f"Too many redirects fetching {url}", permanent=True)

    def probe(self, url: str) -> int:
        """Return the final HTTP status of a URL (following safe redirects) without reading
        the body. Used to confirm fact-check references actually exist."""
        timeout = httpx.Timeout(self.timeout, connect=min(self.timeout, 10.0))
        with httpx.Client(
            transport=self.transport, timeout=timeout, follow_redirects=False, trust_env=False
        ) as client:
            current = url
            for _hop in range(self.max_redirects + 1):
                self._check_target(current)
                try:
                    with client.stream(
                        "GET", current, headers={"User-Agent": self.user_agent}
                    ) as resp:
                        if resp.status_code in (301, 302, 303, 307, 308):
                            current = urljoin(current, resp.headers.get("location", ""))
                            continue
                        return resp.status_code
                except httpx.HTTPError as exc:
                    raise FetchError(f"Network error probing {current}: {exc}") from exc
            raise FetchError("Too many redirects", permanent=True)

    def download_to_file(
        self, url: str, path: str, max_bytes: int, headers: dict[str, str] | None = None
    ) -> int:
        """Stream a (large) file to disk with a hard size cap. Returns bytes written."""
        timeout = httpx.Timeout(get_settings().media_fetch_timeout_seconds, connect=10.0)
        with httpx.Client(
            transport=self.transport, timeout=timeout, follow_redirects=False, trust_env=False
        ) as client:
            current = url
            for _hop in range(self.max_redirects + 1):
                self._check_target(current)
                try:
                    with client.stream(
                        "GET", current, headers={"User-Agent": self.user_agent, **(headers or {})}
                    ) as resp:
                        if resp.status_code in (301, 302, 303, 307, 308):
                            current = urljoin(current, resp.headers.get("location", ""))
                            continue
                        if resp.status_code >= 400:
                            raise FetchError(
                                f"HTTP {resp.status_code} downloading media",
                                permanent=resp.status_code in (401, 403, 404, 410),
                                status=resp.status_code,
                            )
                        total = 0
                        with open(path, "wb") as fh:
                            for chunk in resp.iter_bytes():
                                total += len(chunk)
                                if total > max_bytes:
                                    raise FetchError(
                                        f"Media larger than {max_bytes} bytes", permanent=True
                                    )
                                fh.write(chunk)
                        return total
                except httpx.HTTPError as exc:
                    raise FetchError(f"Network error downloading media: {exc}") from exc
            raise FetchError("Too many redirects", permanent=True)

    def _read_capped(self, resp: httpx.Response) -> bytes:
        declared = resp.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > self.max_bytes:
            raise FetchError(f"Response larger than {self.max_bytes} bytes", permanent=True)
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_bytes():
            total += len(chunk)
            if total > self.max_bytes:
                raise FetchError(f"Response larger than {self.max_bytes} bytes", permanent=True)
            chunks.append(chunk)
        return b"".join(chunks)
