"""Operational CLI.

    python -m app.cli create-admin --email admin@example.com --name "Admin"
    python -m app.cli init-env [--sqlite | --database-url URL]   # write backend/.env
    python -m app.cli check-db                                   # can we connect?
    python -m app.cli init-db                                    # create/upgrade tables
    python -m app.cli ensure-admin                               # prompt if no admin yet
    python -m app.cli demo-seed                                  # sample data (local trial)

The password is read interactively (or from CCIPA_ADMIN_PASSWORD for automation)
so it never appears in shell history.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from sqlalchemy import select, text

from app.core.database import get_engine, is_sqlite, session_scope
from app.models.enums import UserRole
from app.services import audit, users


def _create_admin(args: argparse.Namespace) -> int:
    password = os.environ.get("CCIPA_ADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            print("Passwords do not match", file=sys.stderr)
            return 1
    try:
        with session_scope() as db:
            user = users.create_user(
                db, email=args.email, full_name=args.name, password=password, role=UserRole.ADMIN
            )
            audit.record(
                db,
                "user.created_via_cli",
                entity_type="user",
                entity_id=user.id,
                details={"email": user.email, "role": "admin"},
            )
            print(f"Created admin user id={user.id} email={user.email}")
    except (users.WeakPasswordError, users.ConflictError) as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return 1
    return 0


def _init_env(args: argparse.Namespace) -> int:
    from app.devsetup import SQLITE_URL, write_env

    url = args.database_url or SQLITE_URL
    path = Path(args.path)
    if write_env(path, url, overwrite=args.force):
        print(f"Wrote {path} (database: {'SQLite file' if is_sqlite(url) else 'PostgreSQL'})")
    else:
        print(f"{path} already exists; leaving it unchanged (use --force to replace)")
    return 0


def _create_pg_database(url: str) -> bool:
    """Create the configured PostgreSQL database if the server is up but it is missing."""
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    target = make_url(url)
    name = target.database or ""
    if not name.replace("_", "").isalnum():
        return False
    admin = create_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        print(f"Created database {name!r}")
        return True
    except Exception as exc:
        print(f"Could not create database {name!r}: {_first_line(exc)}", file=sys.stderr)
        return False
    finally:
        admin.dispose()


def _first_line(exc: Exception) -> str:
    text_ = str(getattr(exc, "orig", None) or exc).strip()
    return text_.splitlines()[0] if text_ else type(exc).__name__


def _check_db(args: argparse.Namespace) -> int:
    from app.core.config import get_settings
    from app.core.database import reset_engine

    url = get_settings().database_url
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # report any driver error in plain words
        missing = "does not exist" in str(exc)
        if getattr(args, "create", False) and not is_sqlite(url) and missing:
            if _create_pg_database(url):
                reset_engine()
                return _check_db(argparse.Namespace(create=False))
        print(f"Cannot connect to the database: {_first_line(exc)}", file=sys.stderr)
        return 1
    print("Database OK (" + ("SQLite file" if is_sqlite(url) else "PostgreSQL") + ")")
    return 0


def _init_db(_: argparse.Namespace) -> int:
    from app.core.config import get_settings

    if is_sqlite(get_settings().database_url):
        from app.devsetup import sqlite_sync_schema

        added = sqlite_sync_schema(get_engine())
        if added:
            print("Added new columns: " + ", ".join(added))
        print("SQLite tables ready")
    else:
        from alembic import command
        from alembic.config import Config

        here = Path(__file__).resolve().parent.parent
        cfg = Config(str(here / "alembic.ini"))
        cfg.set_main_option("script_location", str(here / "migrations"))
        command.upgrade(cfg, "head")
        print("PostgreSQL schema is up to date")
    return 0


def _ensure_admin(_: argparse.Namespace) -> int:
    from app.models import User

    with session_scope() as db:
        existing = db.scalar(select(User).where(User.role == UserRole.ADMIN).limit(1))
    if existing is not None:
        print(f"Admin account exists: {existing.email}")
        return 0
    print("No administrator yet. Create one now.")
    print("Password: at least 12 characters, with 3 of: lowercase, uppercase, digit, symbol.")
    email = ""
    while "@" not in email:
        email = input("Email: ").strip()
    name = input("Full name: ").strip() or email
    for _attempt in range(3):
        ns = argparse.Namespace(email=email, name=name)
        if _create_admin(ns) == 0:
            return 0
    return 1


def _discover(args: argparse.Namespace) -> int:
    import json

    from app.discovery import pipeline

    fns = {
        "scan": pipeline.stage_scan,
        "analyse": pipeline.stage_analyse,
        "select": pipeline.stage_rights_and_select,
        "all": pipeline.run_all,
    }
    with session_scope() as db:
        result = fns[args.stage](db)
    print(json.dumps(result, indent=2, default=str, ensure_ascii=False))
    return 0


def _demo_seed(args: argparse.Namespace) -> int:
    from app.demoseed import DemoSeedError, seed

    try:
        seed()
    except DemoSeedError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ccipa")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="Create an administrator account")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.set_defaults(func=_create_admin)

    p = sub.add_parser("init-env", help="Write a local-development .env with fresh secrets")
    p.add_argument("--path", default=".env")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--sqlite", action="store_true", help="use a local SQLite file (default)")
    g.add_argument("--database-url", help="PostgreSQL URL")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=_init_env)

    p = sub.add_parser("check-db", help="Check the database connection")
    p.add_argument(
        "--create",
        action="store_true",
        help="create the PostgreSQL database if the server is up but it is missing",
    )
    p.set_defaults(func=_check_db)
    p = sub.add_parser("discover", help="Run the discovery pipeline now (no Celery needed)")
    p.add_argument("--stage", choices=["scan", "analyse", "select", "all"], default="all")
    p.set_defaults(func=_discover)

    sub.add_parser("init-db", help="Create or migrate tables").set_defaults(func=_init_db)
    sub.add_parser("ensure-admin", help="Create an admin if none exists").set_defaults(
        func=_ensure_admin
    )
    sub.add_parser(
        "demo-seed", help="Load sample data through the whole pipeline (demo AI + sandbox only)"
    ).set_defaults(func=_demo_seed)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
