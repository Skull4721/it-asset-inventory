"""Physical inventory audits: start one per location, scan tags, reconcile, close."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.domain.lifecycle import ACTIVE_STATUSES
from app.domain.reconcile import Reconciliation, normalize_tag, reconcile
from app.models import Asset, InventoryAudit, InventoryScan, Location, User, utcnow
from app.services import ServiceError
from app.services import audit as audit_log

ACTIVE = [s.value for s in ACTIVE_STATUSES]


def list_audits(db: Session, limit: int = 30) -> list[InventoryAudit]:
    stmt = (
        select(InventoryAudit)
        .options(joinedload(InventoryAudit.location))
        .order_by(InventoryAudit.id.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def start(db: Session, actor: User | None, location: Location) -> InventoryAudit:
    already_open = db.scalar(
        select(InventoryAudit.id).where(
            InventoryAudit.location_id == location.id, InventoryAudit.completed_at.is_(None)
        )
    )
    if already_open:
        raise ServiceError(f"An audit for {location.name} is already open (#{already_open}).")
    expected = sorted(
        db.scalars(
            select(Asset.tag).where(Asset.location_id == location.id, Asset.status.in_(ACTIVE))
        )
    )
    audit = InventoryAudit(
        location_id=location.id,
        started_by_id=actor.id if actor else None,
        expected_tags=expected,
    )
    db.add(audit)
    db.flush()
    audit_log.record(
        db,
        actor,
        "inventory_audit",
        audit.id,
        "start",
        summary=f"Started audit of {location.name} ({len(expected)} expected)",
    )
    db.commit()
    return audit


@dataclass(frozen=True)
class ScanOutcome:
    tag: str
    kind: str  # found | misplaced | unknown | duplicate
    asset: Asset | None

    @property
    def message(self) -> str:
        return {
            "found": "Expected here. Marked as found.",
            "misplaced": "Known asset, but records place it elsewhere or it is not active.",
            "unknown": "No asset has this tag.",
            "duplicate": "Already scanned in this audit.",
        }[self.kind]


def scan(db: Session, actor: User | None, audit: InventoryAudit, raw_tag: str) -> ScanOutcome:
    if not audit.is_open:
        raise ServiceError("This audit is closed.")
    tag = normalize_tag(raw_tag)
    if not tag or len(tag) > 32:
        raise ServiceError("Enter a tag (up to 32 characters).")
    asset = db.scalars(
        select(Asset).where(Asset.tag == tag).options(joinedload(Asset.location))
    ).first()
    existing = db.scalar(
        select(InventoryScan.id).where(InventoryScan.audit_id == audit.id, InventoryScan.tag == tag)
    )
    if existing:
        return ScanOutcome(tag, "duplicate", asset)
    db.add(
        InventoryScan(
            audit_id=audit.id,
            tag=tag,
            asset_id=asset.id if asset else None,
            scanned_by_id=actor.id if actor else None,
        )
    )
    try:
        db.commit()
    except IntegrityError:  # two people scanned the same tag at the same moment
        db.rollback()
        return ScanOutcome(tag, "duplicate", asset)
    if asset is None:
        return ScanOutcome(tag, "unknown", None)
    kind = "found" if tag in set(audit.expected_tags) else "misplaced"
    return ScanOutcome(tag, kind, asset)


def results(db: Session, audit: InventoryAudit) -> Reconciliation:
    scanned = set(db.scalars(select(InventoryScan.tag).where(InventoryScan.audit_id == audit.id)))
    known = set(db.scalars(select(Asset.tag).where(Asset.tag.in_(scanned)))) if scanned else set()
    return reconcile(set(audit.expected_tags), scanned, known)


def complete(db: Session, actor: User | None, audit: InventoryAudit, today: date) -> Reconciliation:
    if not audit.is_open:
        raise ServiceError("This audit is already closed.")
    rec = results(db, audit)
    seen = rec.found + rec.misplaced
    if seen:
        db.execute(update(Asset).where(Asset.tag.in_(seen)).values(last_seen_on=today))
    audit.completed_at = utcnow()
    audit_log.record(
        db,
        actor,
        "inventory_audit",
        audit.id,
        "complete",
        {
            "found": [None, len(rec.found)],
            "missing": [None, len(rec.missing)],
            "misplaced": [None, len(rec.misplaced)],
            "unknown": [None, len(rec.unknown)],
        },
        summary=(
            f"Closed audit #{audit.id}: {len(rec.found)} found, {len(rec.missing)} missing, "
            f"{len(rec.unexpected)} unexpected"
        ),
    )
    db.commit()
    return rec
