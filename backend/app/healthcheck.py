"""Container health probe: ``python -m app.healthcheck``.

Calls /health/ready on the local API with a Host header the TrustedHost middleware
accepts (in production TRUSTED_HOSTS is explicit, so plain "localhost" would get 400).
Exits 0 when the API and database are up, 1 otherwise. Standard library only.
"""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request


def probe_host(trusted_hosts: str) -> str:
    """The first concrete host from a TRUSTED_HOSTS value (JSON list or comma-separated)."""
    raw = trusted_hosts.strip().strip("[]")
    for item in raw.split(","):
        host = item.strip().strip("\"'")
        if host and host != "*":
            return "health." + host[2:] if host.startswith("*.") else host
    return "localhost"


def main() -> int:
    port = os.environ.get("PORT", "8000")
    host = probe_host(os.environ.get("TRUSTED_HOSTS", ""))
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/health/ready", headers={"Host": host}
    )
    try:
        with urllib.request.urlopen(request, timeout=4) as response:  # noqa: S310 - fixed local URL
            return 0 if response.status == 200 else 1
    except (urllib.error.URLError, OSError):
        return 1


if __name__ == "__main__":
    sys.exit(main())
