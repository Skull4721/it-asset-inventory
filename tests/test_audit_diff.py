from datetime import UTC, date, datetime

from app.domain.audit_diff import describe, diff, snapshot, to_jsonable
from app.domain.lifecycle import Status


def test_no_changes_gives_empty_diff():
    row = {"tag": "A1", "status": "in_stock", "purchase_date": date(2025, 1, 1)}
    assert diff(row, dict(row)) == {}


def test_reports_only_changed_fields_sorted():
    before = {"tag": "A1", "status": "in_stock", "make": "Dell"}
    after = {"tag": "A1", "status": "deployed", "make": "HP"}
    assert diff(before, after) == {"make": ["Dell", "HP"], "status": ["in_stock", "deployed"]}
    assert list(diff(before, after)) == ["make", "status"]


def test_enum_and_string_compare_equal():
    assert diff({"status": Status.DEPLOYED}, {"status": "deployed"}) == {}


def test_dates_are_serialized_to_iso():
    changes = diff({"warranty_end": date(2027, 1, 1)}, {"warranty_end": date(2028, 1, 1)})
    assert changes == {"warranty_end": ["2027-01-01", "2028-01-01"]}


def test_datetime_serialization():
    assert (
        to_jsonable(datetime(2026, 1, 2, 3, 4, 5, 999, tzinfo=UTC)) == "2026-01-02T03:04:05+00:00"
    )


def test_blank_string_equals_none():
    assert diff({"notes": None}, {"notes": "   "}) == {}
    assert diff({"notes": ""}, {"notes": "fan noise"}) == {"notes": [None, "fan noise"]}


def test_added_and_removed_keys_compare_against_none():
    assert diff({"a": 1}, {"b": 2}) == {"a": [1, None], "b": [None, 2]}


def test_password_fields_are_never_logged():
    assert diff({"password_hash": "x"}, {"password_hash": "y"}) == {}
    assert "password" not in snapshot({"password": "secret", "tag": "A1"})


def test_numbers_are_kept_as_numbers():
    assert diff({"purchase_cost_cents": 100}, {"purchase_cost_cents": 250}) == {
        "purchase_cost_cents": [100, 250]
    }


def test_describe_lines():
    lines = describe({"status": ["in_stock", "deployed"], "notes": [None, "x"]})
    assert lines == ["status: in_stock -> deployed", "notes: (empty) -> x"]
    assert describe({"notes": ["x", None]}) == ["notes: x -> (empty)"]


def test_describe_with_foreign_key_labels():
    labels = {"assigned_person_id": {13: "Drew Ramsey"}}
    lines = describe({"assigned_person_id": [None, 13], "location_id": [1, 2]}, labels)
    assert lines == ["assigned_person_id: (empty) -> Drew Ramsey", "location_id: 1 -> 2"]
