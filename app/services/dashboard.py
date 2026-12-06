"""Dashboard aggregates. Grouping happens in SQL; bucketing by age happens in Python."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.lifecycle import ACTIVE_STATUSES, Status
from app.domain.values import AGE_BUCKETS, age_bucket
from app.models import Asset, AssetType, Department, Location

ACTIVE = [s.value for s in ACTIVE_STATUSES]


@dataclass
class Dashboard:
    total: int
    active: int
    by_status: list[tuple[str, int]]
    by_type: list[tuple[str, int]]
    by_location: list[tuple[str, int]]
    value_by_department: list[tuple[str, int]]  # cents
    age_distribution: list[tuple[str, int]]
    active_value_cents: int

    @staticmethod
    def max_of(rows: list[tuple[str, int]]) -> int:
        return max((n for _, n in rows), default=0) or 1


def build(db: Session, today: date) -> Dashboard:
    status_counts = dict(
        db.execute(select(Asset.status, func.count()).group_by(Asset.status)).all()
    )
    by_status = [(s.label, int(status_counts.get(s.value, 0))) for s in Status]

    by_type = [
        (name, int(n))
        for name, n in db.execute(
            select(AssetType.name, func.count(Asset.id))
            .join(Asset, Asset.asset_type_id == AssetType.id)
            .where(Asset.status.in_(ACTIVE))
            .group_by(AssetType.name)
            .order_by(func.count(Asset.id).desc(), AssetType.name)
        ).all()
    ]
    by_location = [
        (name, int(n))
        for name, n in db.execute(
            select(Location.name, func.count(Asset.id))
            .join(Asset, Asset.location_id == Location.id)
            .where(Asset.status.in_(ACTIVE))
            .group_by(Location.name)
            .order_by(Location.name)
        ).all()
    ]
    # Group by the raw column (NULL = no department) and label in Python: a COALESCE with a
    # bound parameter in both SELECT and GROUP BY is rejected by PostgreSQL's planner.
    value_rows = db.execute(
        select(Department.name, func.sum(Asset.purchase_cost_cents))
        .select_from(Asset)
        .outerjoin(Department, Asset.department_id == Department.id)
        .where(Asset.status.in_(ACTIVE))
        .group_by(Department.name)
    ).all()
    value_by_department = sorted(
        ((name or "Unassigned", int(cents or 0)) for name, cents in value_rows),
        key=lambda row: (-row[1], row[0]),
    )
    purchase_dates = db.scalars(select(Asset.purchase_date).where(Asset.status.in_(ACTIVE))).all()
    ages = Counter(age_bucket(d, today) for d in purchase_dates)
    age_distribution = [(b, ages.get(b, 0)) for b in AGE_BUCKETS]
    if ages.get("Unknown"):
        age_distribution.append(("Unknown", ages["Unknown"]))

    active = sum(n for label, n in by_status if label in {s.label for s in ACTIVE_STATUSES})
    return Dashboard(
        total=sum(n for _, n in by_status),
        active=active,
        by_status=by_status,
        by_type=by_type,
        by_location=by_location,
        value_by_department=value_by_department,
        age_distribution=age_distribution,
        active_value_cents=sum(c for _, c in value_by_department),
    )
