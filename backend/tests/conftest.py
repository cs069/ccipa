"""Test fixtures. Tests run against a real PostgreSQL database (TEST_DATABASE_URL).

The schema is built with the Alembic migrations, so tests also prove the
migrations are correct. No external API is ever contacted.
"""

from __future__ import annotations

import os

from cryptography.fernet import Fernet

TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://ccipa:ccipa@localhost:5432/ccipa_test"
)
os.environ["DATABASE_URL"] = TEST_DB
os.environ["ENVIRONMENT"] = "test"
os.environ["SECRET_KEY"] = "test-secret-key-that-is-long-enough-0123456789"
os.environ["TOKEN_ENCRYPTION_KEYS"] = Fernet.generate_key().decode()
os.environ.pop("REDIS_URL", None)

from collections.abc import Iterator  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core import rate_limit  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.database import get_engine, get_sessionmaker  # noqa: E402
from app.models import Base  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.services import users  # noqa: E402

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STRONG_PASSWORD = "Correct-Horse-42-battery"


def alembic_config() -> Config:
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "migrations"))
    cfg.attributes["database_url"] = TEST_DB
    return cfg


@pytest.fixture(scope="session", autouse=True)
def _schema() -> Iterator[None]:
    get_settings.cache_clear()
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
    yield


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    yield
    names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    rate_limit.reset()


@pytest.fixture(autouse=True)
def _storage(tmp_path) -> Iterator[None]:
    from app.services.storage import LocalStorage, set_storage

    set_storage(LocalStorage(str(tmp_path / "storage")))
    yield
    set_storage(None)


@pytest.fixture
def db() -> Iterator[Session]:
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import app

    with TestClient(app) as c:
        yield c


def make_user(
    db: Session, email: str, role: UserRole = UserRole.VIEWER, password: str = STRONG_PASSWORD
):
    user = users.create_user(
        db, email=email, full_name=email.split("@")[0], password=password, role=role
    )
    db.commit()
    return user


def login(client: TestClient, email: str, password: str = STRONG_PASSWORD) -> dict:
    resp = client.post("/api/v1/auth/login", data={"username": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def auth_header(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


@pytest.fixture
def admin(db: Session):
    return make_user(db, "admin@example.com", UserRole.ADMIN)


@pytest.fixture
def admin_headers(client: TestClient, admin) -> dict[str, str]:
    return auth_header(login(client, "admin@example.com"))


@pytest.fixture
def editor_headers(client: TestClient, db: Session) -> dict[str, str]:
    make_user(db, "editor@example.com", UserRole.EDITOR)
    return auth_header(login(client, "editor@example.com"))


@pytest.fixture
def rights_headers(client: TestClient, db: Session) -> dict[str, str]:
    make_user(db, "rights@example.com", UserRole.RIGHTS_MANAGER)
    return auth_header(login(client, "rights@example.com"))


@pytest.fixture
def viewer_headers(client: TestClient, db: Session) -> dict[str, str]:
    make_user(db, "viewer@example.com", UserRole.VIEWER)
    return auth_header(login(client, "viewer@example.com"))


def create_creator(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    body = {
        "name": "Science Lab",
        "name_zh": "科学实验室",
        "home_platform": "bilibili",
        "platform_handle": "sciencelab",
        "contact_email": "rights@sciencelab.example.cn",
        "country_code": "CN",
        **overrides,
    }
    resp = client.post("/api/v1/creators", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def create_source(
    client: TestClient, headers: dict[str, str], creator_id: int | None, **overrides
) -> dict:
    body = {
        "creator_id": creator_id,
        "name": "Science Lab RSS",
        "source_type": "rss",
        "url": "https://feeds.sciencelab.example.cn/videos.xml",
        **overrides,
    }
    resp = client.post("/api/v1/sources", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()
