"""Portable column types.

PostgreSQL is the supported database. These types keep the PostgreSQL schema
exactly as migrated (JSONB, INET, BIGINT, TIMESTAMPTZ) while also working on
SQLite, which is offered only as a no-install local trial mode.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, BigInteger, DateTime, Integer, String
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.types import TypeDecorator

JSONType = JSON().with_variant(JSONB(), "postgresql")
InetType = String(45).with_variant(INET(), "postgresql")
# SQLite only auto-increments "INTEGER PRIMARY KEY".
BigIntPK = BigInteger().with_variant(Integer(), "sqlite")


class TZDateTime(TypeDecorator[datetime]):
    """Timezone-aware timestamp. SQLite drops tzinfo, so values are read back as UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("naive datetime; timestamps must be timezone-aware")
        if value is not None and getattr(dialect, "name", "") == "sqlite":
            return value.astimezone(UTC)
        return value

    def process_result_value(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
