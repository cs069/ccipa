"""SQLAlchemy engine and session management (synchronous, psycopg3).

Synchronous sessions are used deliberately: the same data-access code is
shared by FastAPI (run in a threadpool) and Celery workers.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        settings = get_settings()
        if is_sqlite(settings.database_url):
            # Local trial mode only (see Settings._production_guards).
            _engine = create_engine(
                settings.database_url, connect_args={"check_same_thread": False}
            )
            event.listen(_engine, "connect", _sqlite_pragmas)
        else:
            _engine = create_engine(
                settings.database_url,
                pool_pre_ping=True,
                pool_size=settings.database_pool_size,
                max_overflow=settings.database_max_overflow,
            )
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    return _engine


def is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def _sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")  # SQLite ignores FKs unless enabled
    cur.execute("PRAGMA journal_mode=WAL")
    cur.close()


def get_sessionmaker() -> sessionmaker[Session]:
    get_engine()
    if _SessionLocal is None:  # pragma: no cover
        raise RuntimeError("Session factory not initialised")
    return _SessionLocal


def reset_engine() -> None:
    """Dispose the engine (used by tests and after fork in workers)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a session that is always closed."""
    session = get_sessionmaker()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for scripts and background tasks."""
    session = get_sessionmaker()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
