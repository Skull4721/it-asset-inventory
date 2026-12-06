from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.domain.lifecycle import Status, TransitionError, WipeMethod
from app.models import Assignment, AuditLog, AuditLogImmutableError
from app.services import ServiceError
from app.services import assets as svc
from app.services import people as people_svc
from tests.conftest import TODAY, asset_data


def log_entries(db, asset_id):
    stmt = select(AuditLog).where(AuditLog.entity_type == "asset", AuditLog.entity_id == asset_id)
    return list(db.scalars(stmt.order_by(AuditLog.id)))


def test_create_records_audit_entry_with_all_fields(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    assert asset.status == Status.IN_STOCK.value
    [entry] = log_entries(db, asset.id)
    assert entry.action == "create"
    assert entry.username == "tech"
    assert entry.changes["tag"] == [None, "NS-LT-0001"]
    assert entry.changes["purchase_date"] == [None, "2025-01-10"]
    assert "notes" not in entry.changes  # empty fields are not noise in the log


def test_duplicate_tag_and_serial_rejected(db, ref):
    svc.create_asset(db, ref.tech, asset_data(ref))
    with pytest.raises(ServiceError) as info:
        svc.create_asset(db, ref.tech, asset_data(ref, serial="sn-ns-lt-0001"))
    assert info.value.errors == [
        "Tag NS-LT-0001 is already in use.",
        "Serial sn-ns-lt-0001 is already in use.",
    ]


def test_unknown_references_rejected(db, ref):
    with pytest.raises(ServiceError) as info:
        svc.create_asset(
            db, ref.tech, asset_data(ref, asset_type_id=999, location_id=998, department_id=997)
        )
    assert len(info.value.errors) == 3


def test_update_logs_only_changed_fields(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.update_asset(db, ref.tech, asset, asset_data(ref, model="Latitude 7450", notes="RAM 32GB"))
    entry = log_entries(db, asset.id)[-1]
    assert entry.action == "update"
    assert entry.changes == {
        "model": ["Latitude 5440", "Latitude 7450"],
        "notes": [None, "RAM 32GB"],
    }


def test_noop_update_writes_nothing(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.update_asset(db, ref.tech, asset, asset_data(ref))
    assert len(log_entries(db, asset.id)) == 1


def test_update_can_keep_own_tag_but_not_take_another(db, ref):
    a = svc.create_asset(db, ref.tech, asset_data(ref, "A1"))
    svc.create_asset(db, ref.tech, asset_data(ref, "A2"))
    with pytest.raises(ServiceError, match="Tag A2 is already in use"):
        svc.update_asset(db, ref.tech, a, asset_data(ref, "A2", serial="SN-A1"))


def test_check_out_and_in_builds_history(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.check_out(db, ref.tech, asset, ref.alice, note="new hire")
    assert asset.status == Status.DEPLOYED.value
    assert asset.assigned_person_id == ref.alice.id

    svc.check_in(db, ref.tech, asset, note="screen scratched")
    assert asset.status == Status.IN_STOCK.value
    assert asset.assigned_person_id is None

    svc.check_out(db, ref.tech, asset, ref.bob)
    history = svc.assignment_history(db, asset.id)
    assert [h.person.full_name for h in history] == ["Bob Example", "Alice Example"]
    assert history[0].checked_in_at is None
    assert history[1].checked_in_at is not None
    assert history[1].note == "new hire | in: screen scratched"
    actions = [e.action for e in log_entries(db, asset.id)]
    assert actions == ["create", "check_out", "check_in", "check_out"]


def test_cannot_check_out_twice(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.check_out(db, ref.tech, asset, ref.alice)
    with pytest.raises(ServiceError, match="already checked out"):
        svc.check_out(db, ref.tech, asset, ref.bob)


def test_cannot_check_out_to_someone_who_left(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    people_svc.mark_left(db, ref.tech, ref.alice, TODAY)
    with pytest.raises(ServiceError, match="has left"):
        svc.check_out(db, ref.tech, asset, ref.alice)


def test_cannot_check_out_retired_asset(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.change_status(db, ref.tech, asset, Status.RETIRED, today=TODAY)
    with pytest.raises(ServiceError, match="Cannot move from retired to deployed"):
        svc.check_out(db, ref.tech, asset, ref.alice)


def test_check_in_requires_checked_out(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    with pytest.raises(ServiceError, match="not checked out"):
        svc.check_in(db, ref.tech, asset)


def test_repair_keeps_assignee_and_returns_to_them(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.check_out(db, ref.tech, asset, ref.alice)
    svc.change_status(db, ref.tech, asset, Status.IN_REPAIR, today=TODAY, note="battery")
    assert asset.assigned_person_id == ref.alice.id
    svc.change_status(db, ref.tech, asset, Status.DEPLOYED, today=TODAY)
    assert asset.status == Status.DEPLOYED.value
    entry = log_entries(db, asset.id)[-2]
    assert entry.summary == "NS-LT-0001: deployed -> in_repair (battery)"


def test_check_in_from_repair(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.check_out(db, ref.tech, asset, ref.alice)
    svc.change_status(db, ref.tech, asset, Status.IN_REPAIR, today=TODAY)
    svc.check_in(db, ref.tech, asset)
    assert asset.status == Status.IN_STOCK.value


def test_invalid_transition_changes_nothing(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    with pytest.raises(TransitionError):
        svc.change_status(
            db,
            ref.tech,
            asset,
            Status.DISPOSED,
            today=TODAY,
            wipe_method="nist_800_88_purge",
            disposal_reference="CERT-1",
        )
    db.refresh(asset)
    assert asset.status == Status.IN_STOCK.value
    assert len(log_entries(db, asset.id)) == 1


def test_full_disposal_flow(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.change_status(db, ref.tech, asset, Status.RETIRED, today=TODAY)
    with pytest.raises(TransitionError):
        svc.change_status(db, ref.admin, asset, Status.DISPOSED, today=TODAY)
    svc.change_status(
        db,
        ref.admin,
        asset,
        Status.DISPOSED,
        today=TODAY,
        wipe_method=WipeMethod.PHYSICAL_DESTRUCTION.value,
        disposal_reference="  ECYCLE-2026-7  ",
    )
    assert asset.disposed_on == TODAY
    assert asset.disposal_reference == "ECYCLE-2026-7"
    entry = log_entries(db, asset.id)[-1]
    assert entry.changes["wipe_method"] == [None, "physical_destruction"]
    assert entry.username == "admin"
    with pytest.raises(ServiceError, match="read-only"):
        svc.update_asset(db, ref.tech, asset, asset_data(ref, notes="sneaky"))


def test_database_enforces_one_open_assignment_per_asset(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    svc.check_out(db, ref.tech, asset, ref.alice)
    db.add(Assignment(asset_id=asset.id, person_id=ref.bob.id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_database_rejects_deployed_without_assignee(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    asset.status = Status.DEPLOYED.value
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_database_rejects_disposed_without_wipe_record(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    asset.status = Status.DISPOSED.value
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_audit_log_cannot_be_edited_through_the_orm(db, ref):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    entry = log_entries(db, asset.id)[0]
    entry.summary = "rewritten history"
    with pytest.raises(AuditLogImmutableError):
        db.flush()
    db.rollback()
    db.delete(log_entries(db, asset.id)[0])
    with pytest.raises(AuditLogImmutableError):
        db.flush()
    db.rollback()


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_log SET summary = 'x'",
        "DELETE FROM audit_log",
    ],
)
def test_audit_log_is_append_only_in_the_database(db, ref, sql):
    svc.create_asset(db, ref.tech, asset_data(ref))
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text(sql))
    db.rollback()
    assert db.scalar(select(AuditLog.id)) is not None


def test_search_filters(db, ref):
    a = svc.create_asset(db, ref.tech, asset_data(ref, "NS-LT-0001"))
    svc.create_asset(
        db,
        ref.tech,
        asset_data(
            ref,
            "WG-MN-0001",
            asset_type_id=ref.monitor.id,
            location_id=ref.wg.id,
            make="LG",
            model="27BN65Q",
        ),
    )
    svc.check_out(db, ref.tech, a, ref.alice)
    f = svc.AssetFilter
    assert [x.tag for x in svc.search(db, f(q="alice"))[0]] == ["NS-LT-0001"]
    assert [x.tag for x in svc.search(db, f(q="27bn"))[0]] == ["WG-MN-0001"]
    assert svc.search(db, f(status="deployed"))[1] == 1
    assert svc.search(db, f(location_id=ref.wg.id))[1] == 1
    assert svc.search(db, f(asset_type_id=ref.laptop.id, department_id=ref.er.id))[1] == 1
    items, total = svc.search(db, f(), page=2, per_page=1)
    assert total == 2 and [x.tag for x in items] == ["WG-MN-0001"]


def test_mark_left_twice_rejected(db, ref):
    people_svc.mark_left(db, ref.tech, ref.bob, date(2026, 5, 1))
    with pytest.raises(ServiceError, match="already marked"):
        people_svc.mark_left(db, ref.tech, ref.bob, date(2026, 5, 2))


def test_create_person_validation(db, ref):
    with pytest.raises(ServiceError) as info:
        people_svc.create_person(
            db, ref.tech, full_name=" ", email="not-an-email", department_id=None, location_id=None
        )
    assert len(info.value.errors) == 2
    with pytest.raises(ServiceError, match="already exists"):
        people_svc.create_person(
            db,
            ref.tech,
            full_name="Alice 2",
            email="ALICE@example.test",
            department_id=None,
            location_id=None,
        )
