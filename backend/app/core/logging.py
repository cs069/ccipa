"""Structured JSON logging with request-id correlation."""

from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

_SENSITIVE_KEYS = {"password", "token", "access_token", "refresh_token", "secret", "authorization"}


_SECRET_IN_TEXT = re.compile(
    r"(?i)((?:access_token|refresh_token|client_secret|fb_exchange_token|code|key|"
    r"api_key|password)=)[^&\s\"']+|(bearer\s+|oauth\s+)[A-Za-z0-9._~+/=-]+"
)


def redact(text: str) -> str:
    """Remove credentials that appear in URLs or headers inside log messages."""
    return _SECRET_IN_TEXT.sub(lambda m: (m.group(1) or m.group(2)) + "***", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
            "request_id": request_id_ctx.get(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(
                {k: ("***" if k.lower() in _SENSITIVE_KEYS else v) for k, v in extra.items()}
            )
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    # Request lines from HTTP clients can contain tokens in query strings; keep them out.
    for name in ("httpx", "httpcore", "openai", "botocore", "boto3", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
