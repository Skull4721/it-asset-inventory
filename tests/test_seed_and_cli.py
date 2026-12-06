"""Seed data and CLI. The seed runs through the real services, so it doubles as an
integration test of a realistic workload."""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import func, select

from app import cli
from app.models import Asset, Assignment, AuditLog
from app.seed import seed
from app.services import alerts, dashboard
from tests.conftest import TODAY


@pytest.fixture
def seeded(db):
    counts = seed(db, TODAY)
    return db, counts


def test_seed_builds_a_realistic_dataset(seeded):
    db, counts = seeded
    assert counts["assets"] == 150
    assert counts["locations"] == 3
    assert db.scalar(select(func.count(Asset.id))) == 150
    assert counts["deployed"] > 50
    assert counts["disposed"] > 0

    report = alerts.build_report(db, TODAY)
    assert report.warranty_total >= 9
    assert report.departed
    assert report.refresh
    assert report.unseen

    board = dashboard.build(db, TODAY)
    assert board.active_value_cents > 0
    assert len(board.by_location) == 3


def test_seed_keeps_invariants(seeded):
    db, _ = seeded
    # Every deployed/in-repair asset with an assignee has exactly one open assignment.
    open_counts = dict(
        db.execute(
            select(Assignment.asset_id, func.count())
            .where(Assignment.checked_in_at.is_(None))
            .group_by(Assignment.asset_id)
        ).all()
    )
    for asset in db.scalars(select(Asset)):
        expected = 1 if asset.assigned_person_id else 0
        assert open_counts.get(asset.id, 0) == expected, asset.tag
        if asset.status == "disposed":
            assert asset.wipe_method and asset.disposal_reference
    assert db.scalar(select(func.count(AuditLog.id))) > 300


def test_seed_tags_follow_site_type_number_convention(seeded):
    db, _ = seeded
    tags = db.scalars(select(Asset.tag)).all()
    assert all(t[:2] in {"NS", "WG", "RV"} and t[-4:].isdigit() for t in tags)
    assert len(set(db.scalars(select(Asset.serial)).all())) == 150


def test_cli_demo_on_fresh_sqlite_file(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{tmp_path / 'demo.db'}"
    monkeypatch.setattr(cli.config, "settings", replace(cli.config.settings, database_url=url))
    cli.main(["demo", "--today", "2026-06-15"])
    out = capsys.readouterr().out
    assert "Database is up to date." in out
    assert "150 assets" in out
    assert "local demo only" in out

    with pytest.raises(SystemExit):
        cli.main(["seed"])  # refuses to seed twice
    assert "refusing to seed" in capsys.readouterr().out


def test_cli_create_user(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{tmp_path / 'users.db'}"
    monkeypatch.setattr(cli.config, "settings", replace(cli.config.settings, database_url=url))
    cli.main(["init-db"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: "a-good-password")
    cli.main(["create-user", "pat", "--role", "technician"])
    assert "Created pat (technician)." in capsys.readouterr().out

    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: "short")
    with pytest.raises(SystemExit):
        cli.main(["create-user", "pat2"])
    assert "at least 10" in capsys.readouterr().out
