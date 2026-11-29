"""Operational CLI.

    python -m app.cli create-admin --email admin@example.com --name "Admin"

The password is read interactively (or from CCIPA_ADMIN_PASSWORD for automation)
so it never appears in shell history.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from app.core.database import session_scope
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ccipa")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="Create an administrator account")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.set_defaults(func=_create_admin)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
