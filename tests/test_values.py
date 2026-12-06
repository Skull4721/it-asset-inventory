from datetime import date

import pytest

from app.domain.values import (
    age_bucket,
    age_in_years,
    format_cents,
    parse_money_to_cents,
    subtract_years,
    warranty_window,
)


@pytest.mark.parametrize(
    ("raw", "cents"),
    [
        ("1299.99", 129_999),
        ("$1,299.99", 129_999),
        (" 1299.9 ", 129_990),
        ("1299", 129_900),
        ("0", 0),
        ("0.05", 5),
        ("$ 12.50", 1250),
    ],
)
def test_parse_money(raw, cents):
    assert parse_money_to_cents(raw) == cents


@pytest.mark.parametrize("raw", ["", "abc", "-5", "1.999", "1.2.3", "12e3", "1,29x", "$"])
def test_parse_money_rejects(raw):
    with pytest.raises(ValueError):
        parse_money_to_cents(raw)


@pytest.mark.parametrize(
    ("cents", "text"),
    [(None, ""), (0, "$0.00"), (5, "$0.05"), (129_999, "$1,299.99"), (-250, "-$2.50")],
)
def test_format_cents(cents, text):
    assert format_cents(cents) == text


def test_subtract_years_handles_leap_day():
    assert subtract_years(date(2028, 2, 29), 4) == date(2024, 2, 29)
    assert subtract_years(date(2028, 2, 29), 1) == date(2027, 2, 28)
    assert subtract_years(date(2026, 6, 15), 4) == date(2022, 6, 15)


@pytest.mark.parametrize(
    ("purchased", "today", "years"),
    [
        (date(2022, 6, 15), date(2026, 6, 15), 4),  # anniversary counts
        (date(2022, 6, 16), date(2026, 6, 15), 3),  # day before anniversary
        (date(2026, 7, 1), date(2026, 6, 15), 0),  # future dates clamp to 0
    ],
)
def test_age_in_years(purchased, today, years):
    assert age_in_years(purchased, today) == years


def test_age_bucket():
    today = date(2026, 6, 15)
    assert age_bucket(None, today) == "Unknown"
    assert age_bucket(date(2026, 1, 1), today) == "< 1 yr"
    assert age_bucket(date(2022, 6, 15), today) == "4-5 yrs"
    assert age_bucket(date(2010, 1, 1), today) == "5+ yrs"


@pytest.mark.parametrize(
    ("days_left", "window"),
    [(-1, None), (0, 30), (30, 30), (31, 60), (60, 60), (61, 90), (90, 90), (91, None)],
)
def test_warranty_window_boundaries(days_left, window):
    today = date(2026, 6, 15)
    end = date.fromordinal(today.toordinal() + days_left)
    assert warranty_window(end, today) == window


def test_warranty_window_none():
    assert warranty_window(None, date(2026, 1, 1)) is None
