from datetime import date

import pytest

from app.domain import csv_rules
from app.domain.csv_rules import Lookups, rows_to_csv, safe_cell, validate_csv
from app.domain.lifecycle import Status

TODAY = date(2026, 6, 15)
LOOKUPS = Lookups(
    types={"laptop": 1, "lt": 1, "monitor": 2},
    locations={"ns": 10, "northside": 10, "wg": 11},
    departments={"emergency": 20, "surgery": 21},
    existing_tags=frozenset({"NS-LT-0001"}),
    existing_serials=frozenset({"SN-EXISTING"}),
)
HEADER = ",".join(csv_rules.COLUMNS)


def check(body: str, header: str = HEADER):
    return validate_csv(f"{header}\n{body}", LOOKUPS, TODAY)


def errors_of(body: str) -> list[str]:
    preview = check(body)
    assert not preview.file_errors, preview.file_errors
    return [e for r in preview.rows for e in r.errors]


def test_valid_row_is_parsed_into_typed_values():
    preview = check(
        'ns-lt-0002,SN1,Laptop,Dell,Latitude,NS,Emergency,2025-01-10,"$1,299.99",2028-01-10,,new'
    )
    assert preview.can_commit
    data = preview.rows[0].data
    assert data == {
        "tag": "NS-LT-0002",
        "serial": "SN1",
        "make": "Dell",
        "model": "Latitude",
        "notes": "new",
        "asset_type_id": 1,
        "location_id": 10,
        "department_id": 20,
        "purchase_date": date(2025, 1, 10),
        "warranty_end": date(2028, 1, 10),
        "purchase_cost_cents": 129_999,
        "status": Status.IN_STOCK,
    }
    assert preview.rows[0].line == 2


def test_lookups_by_name_or_code_case_insensitive():
    preview = check("A1,,LT,,,northside,SURGERY,,,,,")
    assert preview.can_commit
    assert preview.rows[0].data["location_id"] == 10
    assert preview.rows[0].data["department_id"] == 21


def test_minimal_columns_in_any_order():
    preview = validate_csv("Location, Type ,TAG\nWG,monitor,M1\n", LOOKUPS, TODAY)
    assert preview.can_commit
    assert preview.rows[0].data["location_id"] == 11


def test_excel_bom_and_crlf_are_handled():
    text = "﻿tag,type,location\r\nA1,laptop,NS\r\nA2,laptop,NS\r\n"
    preview = validate_csv(text, LOOKUPS, TODAY)
    assert preview.can_commit
    assert [r.data["tag"] for r in preview.rows] == ["A1", "A2"]


def test_blank_lines_are_skipped_and_line_numbers_stay_true():
    preview = check("A1,,laptop,,,NS,,,,,,\n,,,,,,,,,,,\n\nA2,,laptop,,,XX,,,,,,")
    assert len(preview.rows) == 2
    assert preview.rows[1].line == 5
    assert preview.rows[1].errors == ["Unknown location 'XX'."]


def test_quoted_newline_in_notes_keeps_line_numbers_correct():
    preview = check('A1,,laptop,,,NS,,,,,,"line one\nline two"\nA2,,laptop,,,NS,,,,,,')
    assert preview.can_commit
    assert preview.rows[0].data["notes"] == "line one\nline two"
    assert preview.rows[1].line == 4


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "The file is empty."),
        ("   \n  ", "The file is empty."),
        ("tag,make\nA1,Dell", "Missing required column(s): location, type."),
        ("tag,type,location,tag\nA,laptop,NS,B", "Duplicate column(s): tag."),
        ("tag,type,location\n", "The file has a header but no data rows."),
        ("tag,type,location\n\n\n", "The file has a header but no data rows."),
    ],
)
def test_file_level_errors(text, message):
    preview = validate_csv(text, LOOKUPS, TODAY)
    assert preview.file_errors == [message]
    assert not preview.can_commit


def test_unknown_columns_are_a_warning_not_an_error():
    preview = validate_csv("tag,type,location,colour\nA1,laptop,NS,blue", LOOKUPS, TODAY)
    assert preview.warnings == ["Ignoring unknown column(s): colour."]
    assert preview.can_commit
    assert "colour" not in preview.rows[0].raw


def test_wrong_field_count():
    assert errors_of("A1,,laptop") == ["Expected 12 fields, found 3."]


def test_malformed_quoting_is_reported_not_crashed():
    preview = validate_csv('tag,type,location\nA1,laptop,"NS\n', LOOKUPS, TODAY)
    assert preview.file_errors and "Malformed CSV" in preview.file_errors[0]
    assert not preview.can_commit


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (",,laptop,,,NS,,,,,,", ["tag is required."]),
        ("A1,,,,,NS,,,,,,", ["type is required."]),
        ("A1,,laptop,,,,,,,,,", ["location is required."]),
        ("A1,,desk lamp,,,NS,,,,,,", ["Unknown type 'desk lamp'."]),
        ("A1,,laptop,,,NS,Kitchen,,,,,", ["Unknown department 'Kitchen'."]),
        (
            "A1,,laptop,,,NS,,2025-13-01,,,,",
            ["purchase_date: '2025-13-01' is not a date (use YYYY-MM-DD or MM/DD/YYYY)."],
        ),
        ("A1,,laptop,,,NS,,2026-06-16,,,,", ["purchase_date is in the future."]),
        ("A1,,laptop,,,NS,,2025-06-01,,2025-05-31,,", ["warranty_end is before purchase_date."]),
        (
            "A1,,laptop,,,NS,,,12.345,,,",
            ["purchase_cost '12.345' is not a valid amount (e.g. 1299.99)."],
        ),
        ("A1,,laptop,,,NS,,,-50,,,", ["purchase_cost '-50' is not a valid amount (e.g. 1299.99)."]),
        ("A1,,laptop,,,NS,,,,,lost,", ["Unknown status 'lost'."]),
        ("NS-LT-0001,,laptop,,,NS,,,,,,", ["Tag NS-LT-0001 already exists."]),
        ("A1,sn-existing,laptop,,,NS,,,,,,", ["Serial sn-existing already exists."]),
    ],
)
def test_row_level_errors(row, expected):
    assert errors_of(row) == expected


def test_today_is_a_valid_purchase_date_and_us_dates_are_accepted():
    preview = check("A1,,laptop,,,NS,,06/15/2026,,06/15/2029,,")
    assert preview.can_commit
    assert preview.rows[0].data["warranty_end"] == date(2029, 6, 15)


@pytest.mark.parametrize("status", ["deployed", "disposed", "Deployed"])
def test_statuses_that_need_a_workflow_cannot_be_imported(status):
    errs = errors_of(f"A1,,laptop,,,NS,,,,,{status},")
    assert len(errs) == 1 and "cannot be imported" in errs[0]


@pytest.mark.parametrize("status", ["in_stock", "In Repair", "RETIRED", ""])
def test_importable_statuses(status):
    assert errors_of(f"A1,,laptop,,,NS,,,,,{status},") == []


def test_duplicate_tags_within_file_reference_first_line():
    errs = errors_of("a-1,,laptop,,,NS,,,,,,\nA-1 ,,laptop,,,NS,,,,,,")
    assert errs == ["Tag A-1 is also on line 2."]


def test_duplicate_serials_within_file_are_case_insensitive():
    errs = errors_of("A1,abc,laptop,,,NS,,,,,,\nA2,ABC,laptop,,,NS,,,,,,")
    assert errs == ["Serial ABC is also on line 2."]


def test_multiple_errors_on_one_row_are_all_reported():
    errs = errors_of("A1,,toaster,,,Mars,,yesterday,free,,,")
    assert len(errs) == 4


def test_field_length_limits():
    errs = errors_of(f"{'X' * 33},,laptop,,,NS,,,,,,")
    assert "tag is longer than 32 characters." in errs


def test_row_limit(monkeypatch):
    monkeypatch.setattr(csv_rules, "MAX_ROWS", 3)
    body = "\n".join(f"A{i},,laptop,,,NS,,,,,," for i in range(5))
    preview = check(body)
    assert preview.file_errors == ["Too many rows; the limit is 3 per import."]
    assert len(preview.rows) == 3
    assert not preview.can_commit


def test_bad_rows_and_error_count():
    preview = check("A1,,laptop,,,NS,,,,,,\nA2,,nope,,,NS,,,,,,")
    assert [r.line for r in preview.bad_rows] == [3]
    assert preview.error_count == 1
    assert not preview.can_commit


# ----------------------------------------------------------------- export


@pytest.mark.parametrize(
    ("value", "out"),
    [
        (None, ""),
        ('=HYPERLINK("http://x")', '\'=HYPERLINK("http://x")'),
        ("+1+1", "'+1+1"),
        ("-2+3", "'-2+3"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("normal text", "normal text"),
        (-5, "-5"),
        (date(2026, 1, 2), "2026-01-02"),
    ],
)
def test_safe_cell_blocks_formula_injection(value, out):
    assert safe_cell(value) == out


def test_rows_to_csv_quotes_properly():
    out = rows_to_csv(["a", "b"], [["x,y", 'say "hi"'], [None, 3]])
    assert out == 'a,b\n"x,y","say ""hi"""\n,3\n'
