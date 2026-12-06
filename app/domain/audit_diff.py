"""Field-level diffing for the audit log. Pure functions over plain dicts."""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any

Change = tuple[Any, Any]

# Never write these into the audit log, even if a caller passes them in.
REDACTED_FIELDS = frozenset({"password_hash", "password"})


def to_jsonable(value: Any) -> Any:
    """Normalize values so snapshots compare and serialize consistently."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return value if value.strip() else None  # "" and None mean the same thing in forms
    return value


def snapshot(values: dict[str, Any]) -> dict[str, Any]:
    return {k: to_jsonable(v) for k, v in values.items() if k not in REDACTED_FIELDS}


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[Any]]:
    """Return ``{field: [old, new]}`` for every field whose value changed.

    Fields present on only one side are compared against None, so a field being
    added or removed shows up as a change from/to None.
    """
    b, a = snapshot(before), snapshot(after)
    changes: dict[str, list[Any]] = {}
    for key in sorted(set(b) | set(a)):
        old, new = b.get(key), a.get(key)
        if old != new:
            changes[key] = [old, new]
    return changes


def describe(
    changes: dict[str, list[Any]], labels: dict[str, dict[Any, str]] | None = None
) -> list[str]:
    """Human-readable lines for templates: 'status: in_stock -> deployed'.

    ``labels`` maps a field to {raw value: display name}, so foreign keys read as
    'assigned_person_id: (empty) -> Drew Ramsey' instead of a bare id.
    """
    labels = labels or {}

    def show(field: str, value: Any) -> str:
        if value is None:
            return "(empty)"
        name = labels.get(field, {}).get(value)
        return name if name is not None else str(value)

    return [
        f"{field}: {show(field, old)} -> {show(field, new)}"
        for field, (old, new) in changes.items()
    ]
