"""Alert queries with a controlled 'today' (2026-06-15)."""

from datetime import date, timedelta

from app.domain.lifecycle import Status
from app.services import alerts, reference
from app.services import assets as svc
from app.services import people as people_svc
from tests.conftest import TODAY, asset_data


def make(db, ref, tag, **kw):
    return svc.create_asset(db, ref.tech, asset_data(ref, tag, serial=None, **kw))


def tags(items):
    return sorted(a.tag for a in items)


def test_warranty_buckets_and_boundaries(db, ref):
    for days, tag in [
        (-1, "EXPIRED"),
        (0, "D0"),
        (30, "D30"),
        (31, "D31"),
        (60, "D60"),
        (90, "D90"),
        (91, "D91"),
    ]:
        make(db, ref, tag, warranty_end=TODAY + timedelta(days=days))
    buckets = alerts.warranty_expiring(db, TODAY)
    assert tags(buckets[30]) == ["D0", "D30"]
    assert tags(buckets[60]) == ["D31", "D60"]
    assert tags(buckets[90]) == ["D90"]


def test_warranty_alert_ignores_retired_and_missing_dates(db, ref):
    a = make(db, ref, "RET", warranty_end=TODAY + timedelta(days=10))
    svc.change_status(db, ref.tech, a, Status.RETIRED, today=TODAY)
    make(db, ref, "NODATE", warranty_end=None)
    assert sum(len(v) for v in alerts.warranty_expiring(db, TODAY).values()) == 0


def test_refresh_age_uses_per_type_policy(db, ref):
    make(db, ref, "LT-OLD", purchase_date=date(2022, 6, 15))  # exactly 4 years: due
    make(db, ref, "LT-NEW", purchase_date=date(2022, 6, 16))  # one day short
    make(db, ref, "MN-5Y", asset_type_id=ref.monitor.id, purchase_date=date(2021, 1, 1))
    make(db, ref, "LT-NODATE", purchase_date=None)
    assert tags(alerts.past_refresh_age(db, TODAY)) == ["LT-OLD"]

    reference.set_refresh_years(db, ref.admin, ref.monitor, 5)  # configurable per type
    assert tags(alerts.past_refresh_age(db, TODAY)) == ["LT-OLD", "MN-5Y"]


def test_refresh_age_excludes_retired(db, ref):
    a = make(db, ref, "LT-OLD", purchase_date=date(2015, 1, 1))
    svc.change_status(db, ref.tech, a, Status.RETIRED, today=TODAY)
    assert alerts.past_refresh_age(db, TODAY) == []


def test_assets_with_departed_people(db, ref):
    a = make(db, ref, "A1")
    b = make(db, ref, "B1")
    c = make(db, ref, "C1")
    svc.check_out(db, ref.tech, a, ref.alice)
    svc.check_out(db, ref.tech, b, ref.alice)
    svc.check_out(db, ref.tech, c, ref.bob)
    svc.change_status(db, ref.tech, b, Status.IN_REPAIR, today=TODAY)  # still theirs
    assert alerts.assigned_to_departed(db) == []

    people_svc.mark_left(db, ref.tech, ref.alice, TODAY)
    assert tags(alerts.assigned_to_departed(db)) == ["A1", "B1"]

    svc.check_in(db, ref.tech, a)  # recovered
    assert tags(alerts.assigned_to_departed(db)) == ["B1"]


def test_not_seen_in_audit(db, ref):
    year_ago = TODAY - timedelta(days=365)
    make(db, ref, "SEEN-RECENT").last_seen_on = TODAY - timedelta(days=30)
    make(db, ref, "SEEN-EXACTLY-365").last_seen_on = year_ago
    make(db, ref, "SEEN-366").last_seen_on = year_ago - timedelta(days=1)
    make(db, ref, "NEVER-OLD", purchase_date=date(2024, 1, 1))
    make(db, ref, "NEVER-NEW", purchase_date=TODAY - timedelta(days=20))
    make(db, ref, "NEVER-NODATE", purchase_date=None)
    retired = make(db, ref, "RETIRED", purchase_date=date(2020, 1, 1))
    svc.change_status(db, ref.tech, retired, Status.RETIRED, today=TODAY)
    db.commit()
    assert tags(alerts.not_seen_in_audit(db, TODAY)) == ["NEVER-NODATE", "NEVER-OLD", "SEEN-366"]


def test_build_report_totals(db, ref):
    make(db, ref, "W", warranty_end=TODAY + timedelta(days=5), purchase_date=date(2015, 1, 1))
    report = alerts.build_report(db, TODAY)
    assert report.warranty_total == 1
    assert len(report.refresh) == 1
    assert len(report.unseen) == 1
    assert report.total == 3
