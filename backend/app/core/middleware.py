"""HTTP middleware: request ids, security headers, body-size limit, API rate limit."""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.core import rate_limit
from app.core.config import get_settings
from app.core.logging import request_id_ctx

log = logging.getLogger("ccipa.http")


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get("x-request-id", "")
        rid = (
            incoming
            if incoming and len(incoming) <= 64 and incoming.isascii()
            else uuid.uuid4().hex
        )
        token = request_id_ctx.set(rid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        response.headers["X-Request-ID"] = rid
        log.info(
            "request",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": round((time.perf_counter() - start) * 1000, 1),
                    "request_id": rid,
                }
            },
        )
        return response


# The dashboard is a static, same-origin SPA: no inline scripts or styles, no third parties.
DASHBOARD_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; "
    "media-src 'self' blob:; connect-src 'self'; font-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        path = request.url.path
        if path == "/app" or path.startswith("/app/"):
            h.setdefault("Content-Security-Policy", DASHBOARD_CSP)
        elif not path.startswith(("/docs", "/redoc")):
            h.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        if get_settings().is_production:
            h.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
        return response


_MEDIA_UPLOAD = re.compile(r"/source-videos/\d+/media$")


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        super().__init__(app)
        self.max_bytes = max_bytes

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        length = request.headers.get("content-length")
        limit = self.max_bytes
        if _MEDIA_UPLOAD.search(request.url.path):
            # Licensed source media uploads: streamed to disk by the endpoint with its own cap.
            limit = get_settings().media_max_bytes + 1024 * 1024
        if length is not None:
            try:
                too_big = int(length) > limit
            except ValueError:
                return _error(400, "bad_request", "Invalid Content-Length header")
            if too_big:
                return _error(413, "payload_too_large", "Request body too large")
        return await call_next(request)


class ApiRateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path.startswith(("/health", "/app/")):
            return await call_next(request)
        limit = get_settings().api_rate_limit_per_minute
        ip = client_ip(request)
        result = rate_limit.hit(f"api:{ip}", limit, 60)
        if not result.allowed:
            resp = _error(429, "rate_limited", "Too many requests")
            resp.headers["Retry-After"] = str(result.reset_in or 1)
            return resp
        response = await call_next(request)
        response.headers["X-RateLimit-Remaining"] = str(result.remaining)
        return response


def client_ip(request: Request) -> str:
    # Uvicorn is run with --proxy-headers behind Nginx, so request.client is the real client.
    return request.client.host if request.client else "unknown"


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    body = {"error": {"code": code, "message": message}}
    rid = request_id_ctx.get()
    if rid:
        body["error"]["request_id"] = rid
    return JSONResponse(body, status_code=status_code)
