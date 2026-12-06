"""SQLAlchemy 2 ORM models. Keep in sync with migrations/versions (Alembic)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from app.domain.lifecycle import Status
from app.domain.security import Role

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


STATUS_VALUES = tuple(s.value for s in Status)
ROLE_VALUES = tuple(r.value for r in Role)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(f"role IN {ROLE_VALUES!r}", name="role_valid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default=Role.VIEWER.value)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    @property
    def role_enum(self) -> Role:
        return Role(self.role)


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)


class Department(Base):
    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)


class AssetType(Base):
    """Hardware category with its refresh policy (e.g. laptops every 4 years)."""

    __tablename__ = "asset_types"
    __table_args__ = (CheckConstraint("refresh_years > 0", name="refresh_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    refresh_years: Mapped[int] = mapped_column(Integer, default=5)


class Person(Base):
    """Someone who can be assigned hardware. Not necessarily an app user."""

    __tablename__ = "people"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    left_on: Mapped[date | None] = mapped_column(Date)

    department: Mapped[Department | None] = relationship()
    location: Mapped[Location | None] = relationship()


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (
        CheckConstraint(f"status IN {STATUS_VALUES!r}", name="status_valid"),
        CheckConstraint(
            "purchase_cost_cents IS NULL OR purchase_cost_cents >= 0", name="cost_nonneg"
        ),
        CheckConstraint(
            "status <> 'disposed' OR (wipe_method IS NOT NULL AND disposal_reference IS NOT NULL)",
            name="disposal_recorded",
        ),
        CheckConstraint(
            "assigned_person_id IS NULL OR status IN ('deployed', 'in_repair')",
            name="assignee_only_when_assignable",
        ),
        CheckConstraint(
            "status <> 'deployed' OR assigned_person_id IS NOT NULL", name="deployed_has_assignee"
        ),
        Index("ix_assets_status", "status"),
        Index("ix_assets_location_id", "location_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tag: Mapped[str] = mapped_column(String(32), unique=True)
    serial: Mapped[str | None] = mapped_column(String(64), unique=True)
    asset_type_id: Mapped[int] = mapped_column(ForeignKey("asset_types.id"))
    make: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(96))
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    purchase_date: Mapped[date | None] = mapped_column(Date)
    purchase_cost_cents: Mapped[int | None] = mapped_column(Integer)
    warranty_end: Mapped[date | None] = mapped_column(Date)
    assigned_person_id: Mapped[int | None] = mapped_column(ForeignKey("people.id"))
    status: Mapped[str] = mapped_column(String(16), default=Status.IN_STOCK.value)
    notes: Mapped[str | None] = mapped_column(Text)
    last_seen_on: Mapped[date | None] = mapped_column(Date)
    wipe_method: Mapped[str | None] = mapped_column(String(32))
    disposal_reference: Mapped[str | None] = mapped_column(String(120))
    disposed_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    asset_type: Mapped[AssetType] = relationship()
    location: Mapped[Location] = relationship()
    department: Mapped[Department | None] = relationship()
    assigned_person: Mapped[Person | None] = relationship()

    @property
    def status_enum(self) -> Status:
        return Status(self.status)

    # Fields recorded in the audit log when they change.
    AUDITED_FIELDS: ClassVar[tuple[str, ...]] = (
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
        "assigned_person_id",
        "status",
        "notes",
        "wipe_method",
        "disposal_reference",
        "disposed_on",
    )

    def audit_snapshot(self) -> dict[str, Any]:
        return {f: getattr(self, f) for f in self.AUDITED_FIELDS}


class Assignment(Base):
    """Check-out history. An open record (checked_in_at IS NULL) is the current assignee."""

    __tablename__ = "assignments"
    __table_args__ = (
        # At most one open assignment per asset, enforced by the database itself.
        Index(
            "uq_assignments_one_open_per_asset",
            "asset_id",
            unique=True,
            postgresql_where=text("checked_in_at IS NULL"),
            sqlite_where=text("checked_in_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id"), index=True)
    checked_out_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    checked_out_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_in_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(String(255))

    asset: Mapped[Asset] = relationship()
    person: Mapped[Person] = relationship()


class AuditLog(Base):
    """Append-only change log. UPDATE/DELETE are blocked in the ORM and by a Postgres trigger."""

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_entity", "entity_type", "entity_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    username: Mapped[str | None] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(32))
    changes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    summary: Mapped[str | None] = mapped_column(String(255))


class InventoryAudit(Base):
    """A physical inventory count at one location."""

    __tablename__ = "inventory_audits"

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    started_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expected_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    """Snapshot of what records said was at the location when the audit started."""

    location: Mapped[Location] = relationship()
    scans: Mapped[list[InventoryScan]] = relationship(
        back_populates="audit", order_by="InventoryScan.id", cascade="all, delete-orphan"
    )

    @property
    def is_open(self) -> bool:
        return self.completed_at is None


class InventoryScan(Base):
    __tablename__ = "inventory_scans"
    __table_args__ = (UniqueConstraint("audit_id", "tag", name="uq_inventory_scans_audit_tag"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("inventory_audits.id"), index=True)
    tag: Mapped[str] = mapped_column(String(32))
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"))
    scanned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    scanned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    audit: Mapped[InventoryAudit] = relationship(back_populates="scans")


class AuditLogImmutableError(RuntimeError):
    pass


@event.listens_for(Session, "before_flush")
def _protect_audit_log(session: Session, _ctx: Any, _instances: Any) -> None:
    for obj in list(session.dirty) + list(session.deleted):
        if isinstance(obj, AuditLog):
            raise AuditLogImmutableError("audit_log is append-only")
