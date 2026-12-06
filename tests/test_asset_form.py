from datetime import date

from app.domain.asset_form import validate_asset_form

TODAY = date(2026, 6, 15)
BASE = {"tag": "a-1", "asset_type_id": "1", "location_id": "2"}


def test_minimal_valid_form():
    res = validate_asset_form(BASE, TODAY)
    assert res.ok
    assert res.data["tag"] == "A-1"
    assert res.data["department_id"] is None
    assert res.data["purchase_cost_cents"] is None
    assert res.data["serial"] is None


def test_required_and_invalid_choices():
    res = validate_asset_form({"asset_type_id": "abc", "department_id": "x"}, TODAY)
    assert res.errors == {
        "tag": "Required.",
        "asset_type_id": "Invalid choice.",
        "location_id": "Required.",
        "department_id": "Invalid choice.",
    }


def test_dates_and_lengths():
    res = validate_asset_form(
        BASE | {"purchase_date": "2026-02-30", "warranty_end": "2026-01-01", "model": "m" * 97},
        TODAY,
    )
    assert "purchase_date" in res.errors
    assert res.errors["model"] == "Must be at most 96 characters."
    res = validate_asset_form(
        BASE | {"purchase_date": "2026-03-01", "warranty_end": "2026-02-01"}, TODAY
    )
    assert res.errors == {"warranty_end": "Cannot be before the purchase date."}
