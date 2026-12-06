"""Test fixtures.

By default tests run against an in-memory SQLite database (fresh per test). Set
TEST_DATABASE_URL to a PostgreSQL URL (CI does) to run the same suite against Postgres:
the schema is then built with the real Alembic migration, triggers included.
"""

from __future__ import annotations

import os
import re
import warnings
from collections.abc import Iterator
from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import config
from app.db import audit_guard_statements, make_engine, make_sessionmaker
from app.domain import security
from app.domain.security import Role
from app.models import AssetType, Base, Department, Location, Person, User

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
IS_POSTGRES = TEST_DATABASE_URL.startswith("postgresql")
TODAY = date(2026, 6, 15)
PASSWORDS = {"admin": "admin-password-1", "tech": "tech-password-1", "viewer": "viewer-password-1"}


@pytest.fixture(autouse=True, scope="session")
def _fast_password_hashing() -> Iterator[None]:
    """Production scrypt cost is deliberately slow; tests use a cheaper (still real) setting."""
    original = security._N
    security._N = 2**10
    yield
    security._N = original


@pytest.fixture(scope="session")
def pg_engine() -> Iterator[Engine | None]:
    if not IS_POSTGRES:
        yield None
        return
    from alembic import command

    from app.cli import alembic_config

    engine = make_engine(TEST_DATABASE_URL)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    cfg = alembic_config(TEST_DATABASE_URL)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    yield engine
    engine.dispose()


@pytest.fixture
def engine(pg_engine: Engine | None) -> Iterator[Engine]:
    if pg_engine is not None:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        with pg_engine.begin() as conn:
            # TRUNCATE does not fire the row-level append-only trigger on audit_log.
            conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        yield pg_engine
        return
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with eng.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        Base.metadata.create_all(conn)
        for stmt in audit_guard_statements("sqlite"):
            conn.exec_driver_sql(stmt)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    session = make_sessionmaker(engine)()
    yield session
    session.close()


class Ref:
    """Handy reference data created for each test."""

    def __init__(self, db: Session) -> None:
        self.ns = Location(code="NS", name="Northside")
        self.wg = Location(code="WG", name="Westgate")
        self.er = Department(name="Emergency")
        self.surgery = Department(name="Surgery")
        self.laptop = AssetType(code="laptop", name="Laptop", refresh_years=4)
        self.monitor = AssetType(code="monitor", name="Monitor", refresh_years=7)
        db.add_all([self.ns, self.wg, self.er, self.surgery, self.laptop, self.monitor])
        db.flush()
        self.alice = Person(
            full_name="Alice Example",
            email="alice@example.test",
            department_id=self.er.id,
            location_id=self.ns.id,
        )
        self.bob = Person(
            full_name="Bob Example",
            email="bob@example.test",
            department_id=self.surgery.id,
            location_id=self.ns.id,
        )
        db.add_all([self.alice, self.bob])
        users = {}
        for name, role in (
            ("admin", Role.ADMIN),
            ("tech", Role.TECHNICIAN),
            ("viewer", Role.VIEWER),
        ):
            users[name] = User(
                username=name,
                password_hash=security.hash_password(PASSWORDS[name]),
                role=role.value,
            )
        db.add_all(users.values())
        db.commit()
        self.admin, self.tech, self.viewer = users["admin"], users["tech"], users["viewer"]


@pytest.fixture
def ref(db: Session) -> Ref:
    return Ref(db)


def asset_data(ref: Ref, tag: str = "NS-LT-0001", **overrides) -> dict:
    data = {
        "tag": tag,
        "serial": f"SN-{tag}",
        "asset_type_id": ref.laptop.id,
        "make": "Dell",
        "model": "Latitude 5440",
        "location_id": ref.ns.id,
        "department_id": ref.er.id,
        "purchase_date": date(2025, 1, 10),
        "purchase_cost_cents": 129_999,
        "warranty_end": date(2028, 1, 10),
        "notes": None,
    }
    data.update(overrides)
    return data


@pytest.fixture
def app(engine: Engine):
    from app.main import create_app

    settings = replace(
        config.settings,
        database_url="unused",
        secret_key="test-secret",
        base_url="http://testserver",
        session_cookie_secure=False,
    )
    return create_app(settings, engine=engine)


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def csrf_from(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no CSRF token in page"
    return match.group(1)


def login(client: TestClient, username: str) -> str:
    """Sign in and return a CSRF token valid for the new session."""
    token = csrf_from(client.get("/login").text)
    resp = client.post(
        "/login",
        data={"username": username, "password": PASSWORDS[username], "csrf_token": token},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    return csrf_from(client.get("/").text)
