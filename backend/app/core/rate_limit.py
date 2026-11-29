"""Fixed-window rate limiter backed by Redis, with an in-memory fallback.

The in-memory backend is per-process and intended for development/tests;
production deployments must set REDIS_URL so limits apply across workers.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: int
    reset_in: int


class _Backend(Protocol):
    def hit(self, key: str, limit: int, window: int) -> RateLimitResult: ...
    def reset(self) -> None: ...


class MemoryBackend:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[int, float]] = {}

    def hit(self, key: str, limit: int, window: int) -> RateLimitResult:
        now = time.monotonic()
        with self._lock:
            count, start = self._buckets.get(key, (0, now))
            if now - start >= window:
                count, start = 0, now
            count += 1
            self._buckets[key] = (count, start)
            reset_in = max(0, int(window - (now - start)))
            return RateLimitResult(count <= limit, max(0, limit - count), reset_in)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class RedisBackend:
    def __init__(self, url: str) -> None:
        import redis

        self._redis = redis.Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)

    def hit(self, key: str, limit: int, window: int) -> RateLimitResult:
        bucket = f"ccipa:rl:{key}:{int(time.time() // window)}"
        pipe = self._redis.pipeline()
        pipe.incr(bucket)
        pipe.expire(bucket, window)
        count, _ = pipe.execute()
        reset_in = window - int(time.time() % window)
        return RateLimitResult(int(count) <= limit, max(0, limit - int(count)), reset_in)

    def reset(self) -> None:  # pragma: no cover - not used against real redis in tests
        pass


_backend: _Backend | None = None


def get_backend() -> _Backend:
    global _backend
    if _backend is None:
        url = get_settings().redis_url
        _backend = RedisBackend(url) if url else MemoryBackend()
    return _backend


def hit(key: str, limit: int, window: int = 60) -> RateLimitResult:
    try:
        return get_backend().hit(key, limit, window)
    except Exception:  # Redis outage must not take the API down; log and allow.
        log.exception("rate limiter backend failure; allowing request")
        return RateLimitResult(True, limit, window)


def reset() -> None:
    get_backend().reset()
