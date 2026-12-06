"""CSV import validation and export formatting. Pure: takes text + lookups, returns results.

Import is two-step: validate everything and show a preview with row-level errors, then
commit only if the whole file is clean. Partial imports are a classic source of
"half the spreadsheet made it in" confusion, so this is all-or-nothing by design.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.domain.lifecycle import Status
from app.domain.reconcile import normalize_tag
from app.domain.values import parse_money_to_cents

COLUMNS: tuple[str, ...] = (
    "tag",
    "serial",
    "type",
    "make",
    "model",
    "location",
    "department",
    "purchase_date",
    "purchase_cost",
    "warranty_end",
    "status",
    "notes",
)
REQUIRED_COLUMNS: frozenset[str] = frozenset({"tag", "type", "location"})
IMPORTABLE_STATUSES: frozenset[Status] = frozenset(
    {Status.IN_STOCK, Status.IN_REPAIR, Status.RETIRED}
)
MAX_ROWS = 5000
MAX_LENGTHS = {"tag": 32, "serial": 64, "make": 64, "model": 96, "notes": 2000}
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y")


@dataclass(frozen=True)
class Lookups:
    """Reference data the validator needs, keyed by lower-cased code or name."""

    types: dict[str, int]
    locations: dict[str, int]
    departments: dict[str, int]
    existing_tags: frozenset[str] = frozenset()
    existing_serials: frozenset[str] = frozenset()


@dataclass
class RowResult:
    line: int  # 1-based line number in the file, header is line 1
    raw: dict[str, str]
    data: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class ImportPreview:
    rows: list[RowResult] = field(default_factory=list)
    file_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return len(self.file_errors) + sum(len(r.errors) for r in self.rows)

    @property
    def can_commit(self) -> bool:
        return bool(self.rows) and self.error_count == 0

    @property
    def bad_rows(self) -> list[RowResult]:
        return [r for r in self.rows if not r.ok]


def _norm_header(name: str) -> str:
    return name.strip().lower().replace(" ", "_").replace("-", "_")


def parse_date(raw: str) -> date:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()  # noqa: DTZ007 - plain calendar dates
        except ValueError:
            continue
    raise ValueError(f"'{raw}' is not a date (use YYYY-MM-DD or MM/DD/YYYY)")


def validate_csv(text: str, lookups: Lookups, today: date) -> ImportPreview:
    preview = ImportPreview()
    text = text.lstrip("﻿")  # Excel's UTF-8 BOM
    if not text.strip():
        preview.file_errors.append("The file is empty.")
        return preview

    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header_row = next(reader)
        headers = [_norm_header(h) for h in header_row]
    except csv.Error as exc:
        preview.file_errors.append(f"Could not read the CSV header: {exc}")
        return preview

    missing = sorted(REQUIRED_COLUMNS - set(headers))
    if missing:
        preview.file_errors.append(f"Missing required column(s): {', '.join(missing)}.")
        return preview
    dupes = sorted({h for h in headers if headers.count(h) > 1 and h})
    if dupes:
        preview.file_errors.append(f"Duplicate column(s): {', '.join(dupes)}.")
        return preview
    unknown = [h for h in headers if h and h not in COLUMNS]
    if unknown:
        preview.warnings.append(f"Ignoring unknown column(s): {', '.join(unknown)}.")

    seen_tags: dict[str, int] = {}
    seen_serials: dict[str, int] = {}
    try:
        for values in reader:
            line = reader.line_num
            if not any(v.strip() for v in values):
                continue  # blank line
            if len(preview.rows) >= MAX_ROWS:
                preview.file_errors.append(f"Too many rows; the limit is {MAX_ROWS} per import.")
                break
            if len(values) != len(headers):
                row = RowResult(line=line, raw=dict(zip(headers, values, strict=False)))
                row.errors.append(f"Expected {len(headers)} fields, found {len(values)}.")
                preview.rows.append(row)
                continue
            raw = {h: v.strip() for h, v in zip(headers, values, strict=True) if h in COLUMNS}
            row = _validate_row(line, raw, lookups, today)
            _check_uniqueness(row, lookups, seen_tags, seen_serials)
            preview.rows.append(row)
    except csv.Error as exc:
        preview.file_errors.append(f"Malformed CSV near line {reader.line_num}: {exc}")

    if not preview.rows and not preview.file_errors:
        preview.file_errors.append("The file has a header but no data rows.")
    return preview


def _lookup(kind: str, raw: str, table: dict[str, int], errors: list[str]) -> int | None:
    if not raw:
        return None
    found = table.get(raw.lower())
    if found is None:
        errors.append(f"Unknown {kind} '{raw}'.")
    return found


def _validate_row(line: int, raw: dict[str, str], lookups: Lookups, today: date) -> RowResult:
    row = RowResult(line=line, raw=raw)
    errors = row.errors
    data = row.data

    for col, limit in MAX_LENGTHS.items():
        if len(raw.get(col, "")) > limit:
            errors.append(f"{col} is longer than {limit} characters.")

    tag = normalize_tag(raw.get("tag", ""))
    if not tag:
        errors.append("tag is required.")
    data["tag"] = tag
    data["serial"] = raw.get("serial") or None
    data["make"] = raw.get("make") or None
    data["model"] = raw.get("model") or None
    data["notes"] = raw.get("notes") or None

    if not raw.get("type"):
        errors.append("type is required.")
    if not raw.get("location"):
        errors.append("location is required.")
    data["asset_type_id"] = _lookup("type", raw.get("type", ""), lookups.types, errors)
    data["location_id"] = _lookup("location", raw.get("location", ""), lookups.locations, errors)
    data["department_id"] = _lookup(
        "department", raw.get("department", ""), lookups.departments, errors
    )

    for col in ("purchase_date", "warranty_end"):
        value = raw.get(col, "")
        data[col] = None
        if value:
            try:
                data[col] = parse_date(value)
            except ValueError as exc:
                errors.append(f"{col}: {exc}.")
    if data["purchase_date"] and data["purchase_date"] > today:
        errors.append("purchase_date is in the future.")
    if (
        data["purchase_date"]
        and data["warranty_end"]
        and data["warranty_end"] < data["purchase_date"]
    ):
        errors.append("warranty_end is before purchase_date.")

    cost = raw.get("purchase_cost", "")
    data["purchase_cost_cents"] = None
    if cost:
        try:
            data["purchase_cost_cents"] = parse_money_to_cents(cost)
        except ValueError:
            errors.append(f"purchase_cost '{cost}' is not a valid amount (e.g. 1299.99).")

    status_raw = (raw.get("status") or Status.IN_STOCK.value).lower().replace(" ", "_")
    status: Status | None
    try:
        status = Status(status_raw)
    except ValueError:
        errors.append(f"Unknown status '{raw.get('status')}'.")
        status = None
    if status is not None and status not in IMPORTABLE_STATUSES:
        errors.append(
            f"status '{status.value}' cannot be imported; import as in_stock and use check-out "
            "or the disposal workflow so the history is recorded."
        )
    data["status"] = status or Status.IN_STOCK
    return row


def _check_uniqueness(
    row: RowResult,
    lookups: Lookups,
    seen_tags: dict[str, int],
    seen_serials: dict[str, int],
) -> None:
    tag = row.data.get("tag")
    if tag:
        if tag in lookups.existing_tags:
            row.errors.append(f"Tag {tag} already exists.")
        elif tag in seen_tags:
            row.errors.append(f"Tag {tag} is also on line {seen_tags[tag]}.")
        else:
            seen_tags[tag] = row.line
    serial = row.data.get("serial")
    if serial:
        key = serial.upper()
        if key in lookups.existing_serials:
            row.errors.append(f"Serial {serial} already exists.")
        elif key in seen_serials:
            row.errors.append(f"Serial {serial} is also on line {seen_serials[key]}.")
        else:
            seen_serials[key] = row.line


# ---------------------------------------------------------------- export

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: Any) -> str:
    """Stringify for CSV and neutralize spreadsheet formula injection (OWASP guidance)."""
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return str(value)  # numbers are data, not formulas; "-5" stays "-5"
    if value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def rows_to_csv(header: list[str], rows: list[list[Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe_cell(v) for v in row])
    return buf.getvalue()
