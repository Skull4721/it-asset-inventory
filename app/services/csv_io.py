"""CSV import (validate, then commit all-or-nothing) and export."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.domain.csv_rules import COLUMNS, ImportPreview, Lookups, rows_to_csv, validate_csv
from app.domain.values import format_cents
from app.models import Asset, AssetType, Department, Location, User
from app.services import ServiceError
from app.services import audit as audit_log


def build_lookups(db: Session) -> Lookups:
    types: dict[str, int] = {}
    for t in db.scalars(select(AssetType)):
        types[t.code.lower()] = t.id
        types[t.name.lower()] = t.id
    locations: dict[str, int] = {}
    for loc in db.scalars(select(Location)):
        locations[loc.code.lower()] = loc.id
        locations[loc.name.lower()] = loc.id
    departments = {d.name.lower(): d.id for d in db.scalars(select(Department))}
    tags = frozenset(db.scalars(select(Asset.tag)))
    serials = frozenset(s.upper() for s in db.scalars(select(Asset.serial)) if s)
    return Lookups(types, locations, departments, tags, serials)


def preview(db: Session, text: str, today: date) -> ImportPreview:
    return validate_csv(text, build_lookups(db), today)


def commit(db: Session, actor: User | None, text: str, today: date) -> int:
    """Re-validate against current data (the file may be stale), then insert every row."""
    result = preview(db, text, today)
    if not result.can_commit:
        raise ServiceError(f"The file has {result.error_count} problem(s); nothing was imported.")
    created: list[Asset] = []
    for row in result.rows:
        d = row.data
        asset = Asset(
            tag=d["tag"],
            serial=d["serial"],
            asset_type_id=d["asset_type_id"],
            make=d["make"],
            model=d["model"],
            location_id=d["location_id"],
            department_id=d["department_id"],
            purchase_date=d["purchase_date"],
            purchase_cost_cents=d["purchase_cost_cents"],
            warranty_end=d["warranty_end"],
            status=d["status"].value,
            notes=d["notes"],
        )
        db.add(asset)
        created.append(asset)
    db.flush()
    for asset in created:
        audit_log.record(
            db,
            actor,
            "asset",
            asset.id,
            "import",
            audit_log.created_changes(asset.audit_snapshot()),
            summary=f"Imported {asset.tag}",
        )
    db.commit()
    return len(created)


EXPORT_HEADER = [*COLUMNS, "assigned_to", "last_seen_on", "wipe_method", "disposal_reference"]


def export_csv(db: Session) -> str:
    """Export in the import format (plus read-only columns) so files round-trip."""
    stmt = (
        select(Asset)
        .options(
            joinedload(Asset.asset_type),
            joinedload(Asset.location),
            joinedload(Asset.department),
            joinedload(Asset.assigned_person),
        )
        .order_by(Asset.tag)
    )
    rows = []
    for a in db.scalars(stmt).unique():
        rows.append(
            [
                a.tag,
                a.serial,
                a.asset_type.code,
                a.make,
                a.model,
                a.location.code,
                a.department.name if a.department else None,
                a.purchase_date,
                format_cents(a.purchase_cost_cents).replace("$", "").replace(",", ""),
                a.warranty_end,
                a.status,
                a.notes,
                a.assigned_person.full_name if a.assigned_person else None,
                a.last_seen_on,
                a.wipe_method,
                a.disposal_reference,
            ]
        )
    return rows_to_csv(EXPORT_HEADER, rows)
