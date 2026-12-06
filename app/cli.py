"""Command line: python -m app <command>.

init-db      apply database migrations (works for PostgreSQL and SQLite)
seed         load demo data (~150 assets, 3 clinic locations) into an empty database
demo         init-db + seed in one step
create-user  add a user (prompts for the password)
"""

from __future__ import annotations

import argparse
import getpass
import sys
from datetime import date
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app import config
from app.db import make_engine, make_sessionmaker
from app.domain.security import Role
from app.models import Asset
from app.services import ServiceError
from app.services import users as user_service

ROOT = Path(__file__).resolve().parent.parent


def alembic_config(database_url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


def init_db(database_url: str) -> None:
    command.upgrade(alembic_config(database_url), "head")
    print("Database is up to date.")


def seed_db(database_url: str, today: date) -> None:
    from app.seed import DEMO_USERS, seed

    engine = make_engine(database_url)
    try:
        with make_sessionmaker(engine)() as db:
            if db.scalar(select(Asset.id).limit(1)) is not None:
                print("The database already has assets; refusing to seed. Use an empty database.")
                sys.exit(1)
            counts = seed(db, today)
    finally:
        engine.dispose()
    print("Seeded:", ", ".join(f"{v} {k}" for k, v in counts.items()))
    print("\nDemo sign-ins (local demo only, change or delete before real use):")
    for username, password, role in DEMO_USERS:
        print(f"  {username:<12} {password:<22} {role.value}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="apply migrations")
    for name in ("seed", "demo"):
        p = sub.add_parser(name, help="load demo data" if name == "seed" else "init-db + seed")
        p.add_argument(
            "--today",
            type=date.fromisoformat,
            default=None,
            help="pretend today is YYYY-MM-DD when generating dates",
        )
    cu = sub.add_parser("create-user", help="add a user")
    cu.add_argument("username")
    cu.add_argument("--role", choices=[r.value for r in Role], default=Role.VIEWER.value)
    args = parser.parse_args(argv)

    url = config.settings.database_url
    if args.cmd == "init-db":
        init_db(url)
    elif args.cmd in ("seed", "demo"):
        if args.cmd == "demo":
            init_db(url)
        seed_db(url, args.today or config.today())
    elif args.cmd == "create-user":
        password = getpass.getpass("Password (min 10 characters): ")
        engine = make_engine(url)
        try:
            with make_sessionmaker(engine)() as db:
                user = user_service.create_user(db, None, args.username, password, Role(args.role))
        except ServiceError as exc:
            print("Error:", "; ".join(exc.errors))
            sys.exit(1)
        finally:
            engine.dispose()
        print(f"Created {user.username} ({user.role}).")
