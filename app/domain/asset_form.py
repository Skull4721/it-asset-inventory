"""Validate the create/edit asset form. Pure: strings in, typed values + errors out."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.domain.csv_rules import MAX_LENGTHS, parse_date
from app.domain.reconcile import normalize_tag
from app.domain.values import parse_money_to_cents

EDITABLE_FIELDS: tuple[str, ...] = (
    "tag",
    "serial",
    "asset_type_id",
    "make",
    "model",
    "location_id",
    "department_id",
    "purchase_date",
    "purchase_cost",
    "warranty_end",
    "notes",
)


@dataclass
class FormResult:
    data: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def _int_or_none(raw: str) -> int | None:
    raw = raw.strip()
    return int(raw) if raw.isdigit() else None


def validate_asset_form(form: dict[str, str], today: date) -> FormResult:
    """Field-level validation; uniqueness and foreign keys are checked by the service."""
    res = FormResult()
    get = lambda k: (form.get(k) or "").strip()  # noqa: E731

    for col, limit in MAX_LENGTHS.items():
        if len(get(col)) > limit:
            res.errors[col] = f"Must be at most {limit} characters."

    tag = normalize_tag(get("tag"))
    if not tag:
        res.errors["tag"] = "Required."
    res.data["tag"] = tag
    for col in ("serial", "make", "model", "notes"):
        res.data[col] = get(col) or None

    for col, required in (("asset_type_id", True), ("location_id", True), ("department_id", False)):
        value = _int_or_none(get(col))
        if value is None and get(col):
            res.errors[col] = "Invalid choice."
        elif value is None and required:
            res.errors[col] = "Required."
        res.data[col] = value

    for col in ("purchase_date", "warranty_end"):
        res.data[col] = None
        if get(col):
            try:
                res.data[col] = parse_date(get(col))
            except ValueError as exc:
                res.errors[col] = str(exc)
    pd, we = res.data["purchase_date"], res.data["warranty_end"]
    if pd and pd > today:
        res.errors["purchase_date"] = "Cannot be in the future."
    if pd and we and we < pd:
        res.errors["warranty_end"] = "Cannot be before the purchase date."

    res.data["purchase_cost_cents"] = None
    if get("purchase_cost"):
        try:
            res.data["purchase_cost_cents"] = parse_money_to_cents(get("purchase_cost"))
        except ValueError:
            res.errors["purchase_cost"] = "Enter an amount like 1299.99."
    return res
