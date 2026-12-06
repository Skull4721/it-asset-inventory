"""Writing and reading the append-only audit log."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.audit_diff import snapshot
from app.models import AuditLog, User


def record(
    db: Session,
    actor: User | None,
    entity_type: str,
    entity_id: int,
    action: str,
    changes: dict[str, Any] | None = None,
    summary: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        user_id=actor.id if actor else None,
        username=actor.username if actor else "system",
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        changes=changes or {},
        summary=(summary or "")[:255] or None,
    )
    db.add(entry)
    return entry


def created_changes(values: dict[str, Any]) -> dict[str, list[Any]]:
    """Represent a creation as a diff from nothing, skipping empty fields."""
    return {k: [None, v] for k, v in snapshot(values).items() if v is not None}


def history(db: Session, entity_type: str, entity_id: int) -> list[AuditLog]:
    stmt = (
        select(AuditLog)
        .where(AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id)
        .order_by(AuditLog.id.desc())
    )
    return list(db.scalars(stmt))


def recent(
    db: Session, *, entity_type: str | None = None, limit: int = 50, offset: int = 0
) -> list[AuditLog]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit).offset(offset)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    return list(db.scalars(stmt))
