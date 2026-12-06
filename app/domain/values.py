"""Small value helpers: money in integer cents, calendar math, age buckets."""

from __future__ import annotations

import re
from datetime import date

_MONEY_RE = re.compile(r"^\d+(\.\d{1,2})?$")


def parse_money_to_cents(raw: str) -> int:
    """Parse '1,299.99', '$1299.9' or '1299' into cents. Raises ValueError on anything else.

    Money is stored as integer cents so totals are exact on both SQLite and PostgreSQL.
    """
    cleaned = raw.strip().replace(",", "").removeprefix("$").strip()
    if not _MONEY_RE.match(cleaned):
        raise ValueError(f"not a valid amount: {raw!r}")
    whole, _, frac = cleaned.partition(".")
    return int(whole) * 100 + int(frac.ljust(2, "0") or 0)


def format_cents(cents: int | None) -> str:
    if cents is None:
        return ""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100:,}.{cents % 100:02d}"


def subtract_years(day: date, years: int) -> date:
    """Same calendar day N years earlier; Feb 29 maps to Feb 28 in non-leap years."""
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def age_in_years(purchased: date, today: date) -> int:
    """Whole years between purchase and today (birthday-style), never negative."""
    years = (
        today.year - purchased.year - ((today.month, today.day) < (purchased.month, purchased.day))
    )
    return max(years, 0)


AGE_BUCKETS: tuple[str, ...] = ("< 1 yr", "1-2 yrs", "2-3 yrs", "3-4 yrs", "4-5 yrs", "5+ yrs")


def age_bucket(purchased: date | None, today: date) -> str:
    if purchased is None:
        return "Unknown"
    return AGE_BUCKETS[min(age_in_years(purchased, today), len(AGE_BUCKETS) - 1)]


WARRANTY_WINDOWS: tuple[int, ...] = (30, 60, 90)


def warranty_window(warranty_end: date | None, today: date) -> int | None:
    """Smallest alert window (30/60/90 days) the warranty end falls inside, else None.

    A warranty ending today counts (0 days left). Already-expired warranties return None.
    """
    if warranty_end is None:
        return None
    days_left = (warranty_end - today).days
    if days_left < 0:
        return None
    for window in WARRANTY_WINDOWS:
        if days_left <= window:
            return window
    return None
