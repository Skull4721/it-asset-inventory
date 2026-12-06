"""App users (IT staff) and authentication."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.audit_diff import diff
from app.domain.security import (
    DUMMY_HASH,
    Role,
    hash_password,
    password_problems,
    verify_password,
)
from app.models import User
from app.services import ServiceError
from app.services import audit as audit_log


def authenticate(db: Session, username: str, password: str) -> User | None:
    user = db.scalars(
        select(User).where(func.lower(User.username) == username.strip().lower())
    ).first()
    if user is None:
        verify_password(password, DUMMY_HASH)  # equalize timing for unknown usernames
        return None
    if not verify_password(password, user.password_hash) or not user.is_active:
        return None
    return user


def create_user(db: Session, actor: User | None, username: str, password: str, role: Role) -> User:
    username = username.strip()
    errors = password_problems(password)
    if (
        not username
        or len(username) > 64
        or not username.replace(".", "").replace("_", "").replace("-", "").isalnum()
    ):
        errors.append("Username must be 1-64 letters, digits, '.', '_' or '-'.")
    if db.scalar(select(User.id).where(func.lower(User.username) == username.lower())):
        errors.append("That username is taken.")
    if errors:
        raise ServiceError(errors)
    user = User(username=username, password_hash=hash_password(password), role=role.value)
    db.add(user)
    db.flush()
    audit_log.record(
        db,
        actor,
        "user",
        user.id,
        "create",
        {"username": [None, username], "role": [None, role.value]},
        summary=f"Created user {username} ({role.value})",
    )
    db.commit()
    return user


def update_user(db: Session, actor: User, user: User, *, role: Role, is_active: bool) -> User:
    if user.id == actor.id and (role != Role.ADMIN or not is_active):
        raise ServiceError("You cannot demote or deactivate your own account.")
    before = {"role": user.role, "is_active": user.is_active}
    user.role = role.value
    user.is_active = is_active
    changes = diff(before, {"role": user.role, "is_active": user.is_active})
    if changes:
        audit_log.record(
            db, actor, "user", user.id, "update", changes, summary=f"Updated user {user.username}"
        )
        db.commit()
    return user


def list_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).order_by(User.username)))
