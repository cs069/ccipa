"""SQLite is a no-install local trial mode. This checks the schema and core flows work on it.

PostgreSQL remains the tested, supported database (all other tests run on it).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import _sqlite_pragmas
from app.models import Base, Creator, Licence, PlatformAccount, User
from app.models.enums import Platform, RightsStatus, UserRole
from app.services import licences, users
from tests.conftest import STRONG_PASSWORD

PDF = b"%PDF-1.4 evidence"


@pytest.fixture
def sqlite_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'dev.db'}")
    event.listen(engine, "connect", _sqlite_pragmas)
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def test_sqlite_schema_and_licence_flow(sqlite_db: Session) -> None:
    db = sqlite_db
    admin = users.create_user(
        db, email="a@example.com", full_name="A", password=STRONG_PASSWORD, role=UserRole.ADMIN
    )
    db.commit()
    assert users.authenticate(db, "a@example.com", STRONG_PASSWORD).id == admin.id

    creator = Creator(name="Lab")
    db.add(creator)
    db.flush()
    lic = licences.create(
        db,
        {
            "creator_id": creator.id,
            "reference": "A1",
            "licence_type": "written_agreement",
            "valid_from": datetime.now(UTC) - timedelta(days=1),
            "expires_at": datetime.now(UTC) + timedelta(days=30),
            "allow_youtube": True,
            "territories_allowed": ["IN"],
            "attribution_text": "By Lab",
        },
        admin,
    )
    licences.attach_evidence(lic, PDF)
    licences.verify(lic, admin)
    db.commit()
    db.expire_all()
    stored = db.get(Licence, lic.id)
    assert stored.status == RightsStatus.VERIFIED
    assert stored.expires_at.tzinfo is not None  # timestamps come back timezone-aware
    assert stored.territories_allowed == ["IN"]


def test_sqlite_enforces_foreign_keys_and_encryption(sqlite_db: Session) -> None:
    db = sqlite_db
    db.add(Licence(creator_id=999, reference="x", licence_type="x", valid_from=datetime.now(UTC)))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    acct = PlatformAccount(
        platform=Platform.YOUTUBE,
        external_account_id="UC1",
        display_name="c",
        access_token="secret-token",
    )
    db.add(acct)
    db.commit()
    db.expire_all()
    assert db.get(PlatformAccount, acct.id).access_token == "secret-token"


def test_sqlite_lockout_compares_aware_times(sqlite_db: Session) -> None:
    db = sqlite_db
    users.create_user(
        db, email="l@example.com", full_name="L", password=STRONG_PASSWORD, role=UserRole.VIEWER
    )
    db.commit()
    for _ in range(5):
        with pytest.raises(users.AuthenticationError):
            users.authenticate(db, "l@example.com", "wrong")
    db.expire_all()
    with pytest.raises(users.AccountLockedError):
        users.authenticate(db, "l@example.com", STRONG_PASSWORD)
    assert isinstance(db.query(User).one().locked_until, datetime)


def test_sqlite_rejected_in_production() -> None:
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            environment="production",
            secret_key="s" * 40,
            token_encryption_keys="x",
            trusted_hosts=["api.example.com"],
            database_url="sqlite:///./x.db",
        )


def test_sqlite_trial_database_gets_new_columns(tmp_path) -> None:
    """A Phase 2 trial database (no http_etag columns) is upgraded in place."""
    from sqlalchemy import inspect, text

    from app.devsetup import sqlite_sync_schema

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE sources DROP COLUMN http_etag"))
        conn.execute(text("ALTER TABLE sources DROP COLUMN http_last_modified"))
    assert sqlite_sync_schema(engine) == ["sources.http_etag", "sources.http_last_modified"]
    cols = {c["name"] for c in inspect(engine).get_columns("sources")}
    assert {"http_etag", "http_last_modified"} <= cols
    assert sqlite_sync_schema(engine) == []  # idempotent
    engine.dispose()
