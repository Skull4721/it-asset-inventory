"""Alert queries. Every function takes ``today`` explicitly so tests control the clock."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import and_, false, or_, select
from sqlalchemy.orm import Session, joinedload

from app.domain.lifecycle import ACTIVE_STATUSES, ASSIGNABLE_STATUSES
from app.domain.values import WARRANTY_WINDOWS, subtract_years, warranty_window
from app.models import Asset, AssetType, Person

ACTIVE = [s.value for s in ACTIVE_STATUSES]
NOT_SEEN_DAYS = 365


def _base():
    return select(Asset).options(
        joinedload(Asset.asset_type),
        joinedload(Asset.location),
        joinedload(Asset.assigned_person),
    )


def warranty_expiring(db: Session, today: date, within_days: int = 90) -> dict[int, list[Asset]]:
    """Active assets whose warranty ends in [today, today + within_days], bucketed 30/60/90."""
    stmt = (
        _base()
        .where(
            Asset.status.in_(ACTIVE),
            Asset.warranty_end >= today,
            Asset.warranty_end <= today + timedelta(days=within_days),
        )
        .order_by(Asset.warranty_end, Asset.tag)
    )
    buckets: dict[int, list[Asset]] = {w: [] for w in WARRANTY_WINDOWS}
    for asset in db.scalars(stmt).unique():
        window = warranty_window(asset.warranty_end, today)
        if window is not None:
            buckets[window].append(asset)
    return buckets


def past_refresh_age(db: Session, today: date) -> list[Asset]:
    """Active assets older than their type's refresh age (laptops 4 years by default).

    Cut-off dates are computed per type in Python, which keeps the SQL portable between
    PostgreSQL and SQLite (no dialect-specific interval arithmetic).
    """
    types = db.scalars(select(AssetType)).all()
    conditions = [
        and_(
            Asset.asset_type_id == t.id,
            Asset.purchase_date <= subtract_years(today, t.refresh_years),
        )
        for t in types
    ]
    stmt = (
        _base()
        .where(Asset.status.in_(ACTIVE), or_(false(), *conditions))
        .order_by(Asset.purchase_date, Asset.tag)
    )
    return list(db.scalars(stmt).unique())


def assigned_to_departed(db: Session) -> list[Asset]:
    """Hardware still assigned to people who have left: the 'get the laptop back' list."""
    stmt = (
        _base()
        .join(Person, Asset.assigned_person_id == Person.id)
        .where(
            Person.is_active.is_(False), Asset.status.in_([s.value for s in ASSIGNABLE_STATUSES])
        )
        .order_by(Person.left_on, Asset.tag)
    )
    return list(db.scalars(stmt).unique())


def not_seen_in_audit(db: Session, today: date, days: int = NOT_SEEN_DAYS) -> list[Asset]:
    """Active assets not scanned in a physical audit for more than ``days``.

    Assets never audited are measured from their purchase date, so a laptop bought last
    month is not flagged just because no audit has happened yet. Assets with neither
    date are flagged: nobody can say when they were last confirmed to exist.
    """
    cutoff = today - timedelta(days=days)
    stmt = (
        _base()
        .where(
            Asset.status.in_(ACTIVE),
            or_(
                Asset.last_seen_on < cutoff,
                and_(Asset.last_seen_on.is_(None), Asset.purchase_date < cutoff),
                and_(Asset.last_seen_on.is_(None), Asset.purchase_date.is_(None)),
            ),
        )
        .order_by(Asset.last_seen_on.is_(None).desc(), Asset.last_seen_on, Asset.tag)
    )
    return list(db.scalars(stmt).unique())


@dataclass
class AlertReport:
    today: date
    warranty: dict[int, list[Asset]] = field(default_factory=dict)
    refresh: list[Asset] = field(default_factory=list)
    departed: list[Asset] = field(default_factory=list)
    unseen: list[Asset] = field(default_factory=list)

    @property
    def warranty_total(self) -> int:
        return sum(len(v) for v in self.warranty.values())

    @property
    def total(self) -> int:
        return self.warranty_total + len(self.refresh) + len(self.departed) + len(self.unseen)


def build_report(db: Session, today: date) -> AlertReport:
    return AlertReport(
        today=today,
        warranty=warranty_expiring(db, today),
        refresh=past_refresh_age(db, today),
        departed=assigned_to_departed(db),
        unseen=not_seen_in_audit(db, today),
    )
