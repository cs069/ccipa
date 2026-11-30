"""Which publisher handles a platform: real API clients, or the sandbox for local tests."""

from __future__ import annotations

from app.core.config import get_settings
from app.models.enums import Platform
from app.publishing.base import Publisher

_overrides: dict[Platform, Publisher] = {}
_sandbox: Publisher | None = None


def set_publisher(platform: Platform, publisher: Publisher | None) -> None:
    if publisher is None:
        _overrides.pop(platform, None)
    else:
        _overrides[platform] = publisher


def publisher_for(platform: Platform) -> Publisher | None:
    global _sandbox
    if platform in _overrides:
        return _overrides[platform]
    s = get_settings()
    if s.publishing_mode == "sandbox":
        if _sandbox is None:
            from app.publishing.sandbox import SandboxClient

            _sandbox = SandboxClient()
        return _sandbox
    if platform == Platform.YOUTUBE and s.google_client_id and s.google_client_secret:
        from app.publishing.youtube import YouTubeClient

        return YouTubeClient()
    if platform == Platform.FACEBOOK and s.meta_app_id and s.meta_app_secret:
        from app.publishing.facebook import FacebookClient

        return FacebookClient()
    return None


def takedown_client_for(platform: Platform) -> Publisher | None:
    """Used by app.rights.takedown: the same clients perform make-private / delete."""
    return publisher_for(platform)
