from __future__ import annotations

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from app.core.database import get_engine
from app.models import Base
from tests.conftest import alembic_config

EXPECTED_TABLES = {
    "users",
    "creators",
    "sources",
    "source_videos",
    "licences",
    "rights_checks",
    "content",
    "scripts",
    "fact_check_results",
    "media_assets",
    "subtitles",
    "thumbnails",
    "publishing_jobs",
    "publishing_results",
    "platform_accounts",
    "analytics",
    "audit_logs",
    "system_settings",
}


def test_all_required_tables_exist() -> None:
    tables = set(inspect(get_engine()).get_table_names())
    assert EXPECTED_TABLES <= tables


def test_models_match_migrations() -> None:
    with get_engine().connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"Models and migrations differ: {diff}"


def test_downgrade_and_upgrade_round_trip() -> None:
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    assert "users" not in inspect(get_engine()).get_table_names()
    command.upgrade(cfg, "head")
    assert EXPECTED_TABLES <= set(inspect(get_engine()).get_table_names())


def test_every_foreign_key_column_is_indexed_or_leading() -> None:
    """Spot-check that hot FK lookups are indexed."""
    insp = inspect(get_engine())
    for table, column in [
        ("sources", "creator_id"),
        ("licences", "creator_id"),
        ("fact_check_results", "content_id"),
        ("media_assets", "content_id"),
    ]:
        indexed = {c for ix in insp.get_indexes(table) for c in ix["column_names"]}
        assert column in indexed, f"{table}.{column} not indexed"
