"""Asset use cases: create, edit, lifecycle changes, check-out and check-in."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.domain.audit_diff import diff
from app.domain.lifecycle import (
    Status,
    TransitionContext,
    TransitionError,
    ensure_transition,
)
from app.domain.reconcile import normalize_tag
from app.models import Asset, AssetType, Assignment, Department, Location, Person, User, utcnow
from app.services import ServiceError
from app.services import audit as audit_log

ASSET_COLUMNS = (
    "tag",
    "serial",
    "asset_type_id",
    "make",
    "model",
    "location_id",
    "department_id",
    "purchase_date",
    "purchase_cost_cents",
    "warranty_end",
    "notes",
)


def get_by_tag(db: Session, tag: str) -> Asset | None:
    stmt = (
        select(Asset)
        .where(Asset.tag == normalize_tag(tag))
        .options(
            joinedload(Asset.asset_type),
            joinedload(Asset.location),
            joinedload(Asset.department),
            joinedload(Asset.assigned_person),
        )
    )
    return db.scalars(stmt).first()


@dataclass(frozen=True)
class AssetFilter:
    q: str = ""
    status: str = ""
    asset_type_id: int | None = None
    location_id: int | None = None
    department_id: int | None = None


def _filtered(stmt: Any, f: AssetFilter) -> Any:
    if f.q:
        like = f"%{f.q.strip().lower()}%"
        stmt = stmt.outerjoin(Person, Asset.assigned_person_id == Person.id).where(
            or_(
                func.lower(Asset.tag).like(like),
                func.lower(Asset.serial).like(like),
                func.lower(Asset.make).like(like),
                func.lower(Asset.model).like(like),
                func.lower(Person.full_name).like(like),
            )
        )
    if f.status:
        stmt = stmt.where(Asset.status == f.status)
    if f.asset_type_id:
        stmt = stmt.where(Asset.asset_type_id == f.asset_type_id)
    if f.location_id:
        stmt = stmt.where(Asset.location_id == f.location_id)
    if f.department_id:
        stmt = stmt.where(Asset.department_id == f.department_id)
    return stmt


def search(
    db: Session, f: AssetFilter, *, page: int = 1, per_page: int = 50
) -> tuple[list[Asset], int]:
    total = db.scalar(_filtered(select(func.count(Asset.id)), f)) or 0
    stmt = (
        _filtered(select(Asset), f)
        .options(
            joinedload(Asset.asset_type),
            joinedload(Asset.location),
            joinedload(Asset.assigned_person),
        )
        .order_by(Asset.tag)
        .limit(per_page)
        .offset((max(page, 1) - 1) * per_page)
    )
    return list(db.scalars(stmt).unique()), total


def _check_references(db: Session, data: dict[str, Any], exclude_id: int | None) -> list[str]:
    errors = []
    if data.get("asset_type_id") and db.get(AssetType, data["asset_type_id"]) is None:
        errors.append("Unknown asset type.")
    if data.get("location_id") and db.get(Location, data["location_id"]) is None:
        errors.append("Unknown location.")
    if data.get("department_id") and db.get(Department, data["department_id"]) is None:
        errors.append("Unknown department.")
    dup_tag = select(Asset.id).where(Asset.tag == data["tag"])
    if exclude_id:
        dup_tag = dup_tag.where(Asset.id != exclude_id)
    if db.scalar(dup_tag):
        errors.append(f"Tag {data['tag']} is already in use.")
    if data.get("serial"):
        dup_serial = select(Asset.id).where(func.upper(Asset.serial) == data["serial"].upper())
        if exclude_id:
            dup_serial = dup_serial.where(Asset.id != exclude_id)
        if db.scalar(dup_serial):
            errors.append(f"Serial {data['serial']} is already in use.")
    return errors


def create_asset(db: Session, actor: User | None, data: dict[str, Any]) -> Asset:
    values = {k: data.get(k) for k in ASSET_COLUMNS}
    errors = _check_references(db, values, exclude_id=None)
    if errors:
        raise ServiceError(errors)
    asset = Asset(**values, status=Status.IN_STOCK.value)
    db.add(asset)
    _flush_or_conflict(db)
    audit_log.record(
        db,
        actor,
        "asset",
        asset.id,
        "create",
        audit_log.created_changes(asset.audit_snapshot()),
        summary=f"Created {asset.tag}",
    )
    db.commit()
    return asset


def update_asset(db: Session, actor: User | None, asset: Asset, data: dict[str, Any]) -> Asset:
    if asset.status_enum == Status.DISPOSED:
        raise ServiceError("Disposed assets are read-only.")
    values = {k: data.get(k) for k in ASSET_COLUMNS}
    errors = _check_references(db, values, exclude_id=asset.id)
    if errors:
        raise ServiceError(errors)
    before = asset.audit_snapshot()
    for key, value in values.items():
        setattr(asset, key, value)
    changes = diff(before, asset.audit_snapshot())
    if not changes:
        return asset
    _flush_or_conflict(db)
    audit_log.record(db, actor, "asset", asset.id, "update", changes, summary=f"Edited {asset.tag}")
    db.commit()
    return asset


def change_status(
    db: Session,
    actor: User | None,
    asset: Asset,
    target: Status,
    *,
    today: date,
    wipe_method: str | None = None,
    disposal_reference: str | None = None,
    note: str | None = None,
) -> Asset:
    """Move an asset through the lifecycle. Check-out/check-in have their own functions."""
    ctx = TransitionContext(
        has_assignee=asset.assigned_person_id is not None,
        wipe_method=wipe_method,
        disposal_reference=disposal_reference,
    )
    ensure_transition(asset.status_enum, target, ctx)
    before = asset.audit_snapshot()
    asset.status = target.value
    if target == Status.DISPOSED:
        asset.wipe_method = wipe_method
        asset.disposal_reference = (disposal_reference or "").strip()
        asset.disposed_on = today
    elif target == Status.IN_STOCK and before["status"] == Status.RETIRED.value:
        asset.disposed_on = None
    changes = diff(before, asset.audit_snapshot())
    _flush_or_conflict(db)
    summary = f"{asset.tag}: {before['status']} -> {target.value}"
    if note:
        summary += f" ({note.strip()})"
    audit_log.record(db, actor, "asset", asset.id, "status", changes, summary=summary)
    db.commit()
    return asset


def open_assignment(db: Session, asset: Asset) -> Assignment | None:
    stmt = select(Assignment).where(
        Assignment.asset_id == asset.id, Assignment.checked_in_at.is_(None)
    )
    return db.scalars(stmt).first()


def check_out(
    db: Session, actor: User | None, asset: Asset, person: Person, note: str | None = None
) -> Assignment:
    if not person.is_active:
        raise ServiceError(f"{person.full_name} has left the organization.")
    if asset.assigned_person_id is not None:
        raise ServiceError("Asset is already checked out. Check it in first.")
    try:
        ensure_transition(asset.status_enum, Status.DEPLOYED, TransitionContext(has_assignee=True))
    except TransitionError as exc:
        raise ServiceError(exc.errors) from exc
    before = asset.audit_snapshot()
    assignment = Assignment(
        asset_id=asset.id,
        person_id=person.id,
        checked_out_by_id=actor.id if actor else None,
        note=(note or "").strip()[:255] or None,
    )
    db.add(assignment)
    asset.assigned_person_id = person.id
    asset.status = Status.DEPLOYED.value
    _flush_or_conflict(db, "Asset was checked out by someone else. Reload and try again.")
    audit_log.record(
        db,
        actor,
        "asset",
        asset.id,
        "check_out",
        diff(before, asset.audit_snapshot()),
        summary=f"{asset.tag} checked out to {person.full_name}",
    )
    db.commit()
    return assignment


def check_in(db: Session, actor: User | None, asset: Asset, note: str | None = None) -> Assignment:
    current = open_assignment(db, asset)
    if current is None or asset.assigned_person_id is None:
        raise ServiceError("Asset is not checked out.")
    before = asset.audit_snapshot()
    person_name = asset.assigned_person.full_name if asset.assigned_person else "unknown"
    current.checked_in_at = utcnow()
    current.checked_in_by_id = actor.id if actor else None
    if note:
        current.note = ((current.note or "") + f" | in: {note.strip()}")[:255]
    asset.assigned_person_id = None
    asset.status = Status.IN_STOCK.value
    _flush_or_conflict(db)
    audit_log.record(
        db,
        actor,
        "asset",
        asset.id,
        "check_in",
        diff(before, asset.audit_snapshot()),
        summary=f"{asset.tag} checked in from {person_name}",
    )
    db.commit()
    return current


def assignment_history(db: Session, asset_id: int) -> list[Assignment]:
    stmt = (
        select(Assignment)
        .where(Assignment.asset_id == asset_id)
        .options(joinedload(Assignment.person))
        .order_by(Assignment.checked_out_at.desc(), Assignment.id.desc())
    )
    return list(db.scalars(stmt))


def _flush_or_conflict(db: Session, message: str = "Conflicts with existing data.") -> None:
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ServiceError(message) from exc
