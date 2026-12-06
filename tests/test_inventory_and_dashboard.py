from datetime import date

import pytest
from sqlalchemy import select

from app.domain.lifecycle import Status
from app.models import AuditLog
from app.services import ServiceError, dashboard, inventory
from app.services import assets as svc
from tests.conftest import TODAY, asset_data


def make(db, ref, tag, **kw):
    return svc.create_asset(db, ref.tech, asset_data(ref, tag, serial=None, **kw))


@pytest.fixture
def site(db, ref):
    for tag in ("NS-1", "NS-2", "NS-3"):
        make(db, ref, tag)
    retired = make(db, ref, "NS-OLD")
    svc.change_status(db, ref.tech, retired, Status.RETIRED, today=TODAY)
    make(db, ref, "WG-1", location_id=ref.wg.id)
    return ref


def test_start_snapshots_active_assets_at_location(db, site):
    audit = inventory.start(db, site.tech, site.ns)
    assert audit.expected_tags == ["NS-1", "NS-2", "NS-3"]
    with pytest.raises(ServiceError, match="already open"):
        inventory.start(db, site.tech, site.ns)
    inventory.start(db, site.tech, site.wg)  # other locations are independent


def test_scan_outcomes(db, site):
    audit = inventory.start(db, site.tech, site.ns)
    assert inventory.scan(db, site.tech, audit, " ns-1 ").kind == "found"
    assert inventory.scan(db, site.tech, audit, "NS-1").kind == "duplicate"
    assert inventory.scan(db, site.tech, audit, "WG-1").kind == "misplaced"
    assert inventory.scan(db, site.tech, audit, "NS-OLD").kind == "misplaced"  # retired, yet here
    unknown = inventory.scan(db, site.tech, audit, "GHOST-9")
    assert unknown.kind == "unknown" and unknown.asset is None
    assert "No asset" in unknown.message
    with pytest.raises(ServiceError):
        inventory.scan(db, site.tech, audit, "   ")
    with pytest.raises(ServiceError):
        inventory.scan(db, site.tech, audit, "X" * 33)

    rec = inventory.results(db, audit)
    assert rec.found == ["NS-1"]
    assert rec.missing == ["NS-2", "NS-3"]
    assert rec.misplaced == ["NS-OLD", "WG-1"]
    assert rec.unknown == ["GHOST-9"]


def test_complete_updates_last_seen_and_locks_audit(db, site):
    audit = inventory.start(db, site.tech, site.ns)
    inventory.scan(db, site.tech, audit, "NS-1")
    inventory.scan(db, site.tech, audit, "WG-1")
    rec = inventory.complete(db, site.tech, audit, date(2026, 6, 20))
    assert len(rec.missing) == 2

    seen = {a.tag: a.last_seen_on for a in svc.search(db, svc.AssetFilter())[0]}
    assert seen["NS-1"] == date(2026, 6, 20)
    assert seen["WG-1"] == date(2026, 6, 20)
    assert seen["NS-2"] is None

    with pytest.raises(ServiceError, match="closed"):
        inventory.scan(db, site.tech, audit, "NS-2")
    with pytest.raises(ServiceError, match="already closed"):
        inventory.complete(db, site.tech, audit, TODAY)
    entry = db.scalars(select(AuditLog).where(AuditLog.action == "complete")).one()
    assert entry.changes["missing"] == [None, 2]
    assert inventory.list_audits(db)[0].id == audit.id


def test_dashboard_aggregates(db, ref):
    a = make(db, ref, "A", purchase_cost_cents=100_00, purchase_date=date(2026, 1, 1))
    make(
        db,
        ref,
        "B",
        purchase_cost_cents=250_50,
        department_id=ref.surgery.id,
        purchase_date=date(2020, 1, 1),
    )
    make(
        db,
        ref,
        "C",
        purchase_cost_cents=None,
        department_id=None,
        purchase_date=None,
        asset_type_id=ref.monitor.id,
        location_id=ref.wg.id,
    )
    old = make(db, ref, "D", purchase_cost_cents=999_99)
    svc.change_status(db, ref.tech, old, Status.RETIRED, today=TODAY)
    svc.check_out(db, ref.tech, a, ref.alice)

    board = dashboard.build(db, TODAY)
    assert board.total == 4
    assert board.active == 3
    assert dict(board.by_status) == {
        "In stock": 2,
        "Deployed": 1,
        "In repair": 0,
        "Retired": 1,
        "Disposed": 0,
    }
    assert dict(board.by_type) == {"Laptop": 2, "Monitor": 1}
    assert dict(board.by_location) == {"Northside": 2, "Westgate": 1}
    # Retired assets are excluded from in-service value; no department -> "Unassigned".
    assert board.value_by_department == [
        ("Surgery", 250_50),
        ("Emergency", 100_00),
        ("Unassigned", 0),
    ]
    assert board.active_value_cents == 350_50
    ages = dict(board.age_distribution)
    assert ages == {
        "< 1 yr": 1,
        "1-2 yrs": 0,
        "2-3 yrs": 0,
        "3-4 yrs": 0,
        "4-5 yrs": 0,
        "5+ yrs": 1,
        "Unknown": 1,
    }
    assert dashboard.Dashboard.max_of([]) == 1


def test_dashboard_empty_database(db, ref):
    board = dashboard.build(db, TODAY)
    assert board.total == 0
    assert board.by_type == []
    assert "Unknown" not in dict(board.age_distribution)
