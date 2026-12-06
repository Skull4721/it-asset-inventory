"""People (assignees): create and record departures."""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.domain.audit_diff import diff
from app.models import Asset, Assignment, Person, User
from app.services import ServiceError
from app.services import audit as audit_log


def list_people(db: Session, *, include_left: bool = True) -> list[Person]:
    stmt = select(Person).options(joinedload(Person.department), joinedload(Person.location))
    if not include_left:
        stmt = stmt.where(Person.is_active.is_(True))
    return list(db.scalars(stmt.order_by(Person.full_name)))


def create_person(
    db: Session,
    actor: User | None,
    *,
    full_name: str,
    email: str | None,
    department_id: int | None,
    location_id: int | None,
) -> Person:
    full_name = full_name.strip()
    email = (email or "").strip().lower() or None
    errors = []
    if not full_name:
        errors.append("Name is required.")
    if email and ("@" not in email or len(email) > 254):
        errors.append("Email address looks invalid.")
    if email and db.scalar(select(Person.id).where(func.lower(Person.email) == email)):
        errors.append("Someone with that email already exists.")
    if errors:
        raise ServiceError(errors)
    person = Person(
        full_name=full_name, email=email, department_id=department_id, location_id=location_id
    )
    db.add(person)
    db.flush()
    audit_log.record(
        db,
        actor,
        "person",
        person.id,
        "create",
        audit_log.created_changes({"full_name": full_name, "email": email}),
        summary=f"Added {full_name}",
    )
    db.commit()
    return person


def mark_left(db: Session, actor: User | None, person: Person, left_on: date) -> Person:
    """Record a departure. Their hardware stays assigned so it shows up on the alerts page."""
    if not person.is_active:
        raise ServiceError(f"{person.full_name} is already marked as left.")
    before = {"is_active": person.is_active, "left_on": person.left_on}
    person.is_active = False
    person.left_on = left_on
    audit_log.record(
        db,
        actor,
        "person",
        person.id,
        "left",
        diff(before, {"is_active": False, "left_on": left_on}),
        summary=f"{person.full_name} left on {left_on.isoformat()}",
    )
    db.commit()
    return person


def current_assets(db: Session, person_id: int) -> list[Asset]:
    stmt = (
        select(Asset)
        .where(Asset.assigned_person_id == person_id)
        .options(joinedload(Asset.asset_type))
        .order_by(Asset.tag)
    )
    return list(db.scalars(stmt))


def assignment_history(db: Session, person_id: int) -> list[Assignment]:
    stmt = (
        select(Assignment)
        .where(Assignment.person_id == person_id)
        .options(joinedload(Assignment.asset))
        .order_by(Assignment.checked_out_at.desc(), Assignment.id.desc())
    )
    return list(db.scalars(stmt))
