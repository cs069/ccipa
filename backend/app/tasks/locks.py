"""Cross-worker mutual exclusion using PostgreSQL advisory locks.

Prevents two workers (or a late run and the next scheduled run) from executing the same
stage concurrently. On SQLite (local trial) there is a single process, so no lock is taken.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import Session


def _key(name: str) -> int:
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)


@contextmanager
def advisory_lock(db: Session, name: str) -> Iterator[bool]:
    """Hold a session-level advisory lock on a *dedicated* connection.

    The lock must live on a connection that is not returned to the pool mid-run, because the
    work session commits (and may swap connections) many times while the stage executes.
    """
    engine = db.get_bind()
    if engine.dialect.name != "postgresql":
        yield True
        return
    key = _key(name)
    with engine.connect() as conn:
        got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar())
        conn.commit()
        try:
            yield got
        finally:
            if got:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                conn.commit()
