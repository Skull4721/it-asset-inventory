"""Reference data: locations, departments, asset types and their refresh policy."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AssetType, Department, Location, Person, User
from app.services import ServiceError
from app.services import audit as audit_log

MAX_REFRESH_YEARS = 15


def locations(db: Session) -> list[Location]:
    return list(db.scalars(select(Location).order_by(Location.name)))


def departments(db: Session) -> list[Department]:
    return list(db.scalars(select(Department).order_by(Department.name)))


def asset_types(db: Session) -> list[AssetType]:
    return list(db.scalars(select(AssetType).order_by(AssetType.name)))


def set_refresh_years(db: Session, actor: User, asset_type: AssetType, years: int) -> AssetType:
    if not 1 <= years <= MAX_REFRESH_YEARS:
        raise ServiceError(f"Refresh age must be between 1 and {MAX_REFRESH_YEARS} years.")
    if years == asset_type.refresh_years:
        return asset_type
    old = asset_type.refresh_years
    asset_type.refresh_years = years
    audit_log.record(
        db,
        actor,
        "asset_type",
        asset_type.id,
        "update",
        {"refresh_years": [old, years]},
        summary=f"{asset_type.name} refresh age {old} -> {years} years",
    )
    db.commit()
    return asset_type


def fk_labels(db: Session) -> dict[str, dict[int, str]]:
    """Display names for foreign-key fields, used to make change-log diffs readable."""
    return {
        "asset_type_id": {t.id: t.name for t in asset_types(db)},
        "location_id": {loc.id: loc.name for loc in locations(db)},
        "department_id": {d.id: d.name for d in departments(db)},
        "assigned_person_id": dict(db.execute(select(Person.id, Person.full_name)).all()),
    }
