"""End-to-end HTTP tests: auth, roles, CSRF, sessions, and the main workflows."""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import select

from app.models import Asset, AuditLog, InventoryAudit, Person, User
from app.services import assets as svc
from tests.conftest import PASSWORDS, asset_data, csrf_from, login

# ----------------------------------------------------------------- authentication


def test_pages_require_login_and_remember_destination(client, ref):
    resp = client.get("/assets?status=deployed", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login?next=/assets%3Fstatus%3Ddeployed"


def test_htmx_requests_get_a_redirect_header_instead_of_html(client, ref):
    resp = client.get("/assets", headers={"HX-Request": "true"}, follow_redirects=False)
    assert resp.status_code == 401
    assert resp.headers["HX-Redirect"].startswith("/login")


def test_wrong_password_and_unknown_user_look_identical(client, ref):
    token = csrf_from(client.get("/login").text)
    bad_pw = client.post(
        "/login", data={"username": "admin", "password": "nope-nope-nope", "csrf_token": token}
    )
    no_user = client.post(
        "/login", data={"username": "ghost", "password": "nope-nope-nope", "csrf_token": token}
    )
    assert bad_pw.status_code == no_user.status_code == 401
    assert "Wrong username or password." in bad_pw.text
    assert "Wrong username or password." in no_user.text


def test_login_is_case_insensitive_on_username_and_redirects_to_next(client, ref):
    token = csrf_from(client.get("/login").text)
    resp = client.post(
        "/login",
        data={
            "username": "ADMIN",
            "password": PASSWORDS["admin"],
            "csrf_token": token,
            "next": "/alerts",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/alerts"


@pytest.mark.parametrize("target", ["//evil.example/x", "https://evil.example", "/\\evil", ""])
def test_login_never_redirects_off_site(client, ref, target):
    token = csrf_from(client.get("/login").text)
    resp = client.post(
        "/login",
        data={
            "username": "admin",
            "password": PASSWORDS["admin"],
            "csrf_token": token,
            "next": target,
        },
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/"


def test_login_rotates_csrf_token(client, ref):
    before = csrf_from(client.get("/login").text)
    after = login(client, "viewer")
    assert before != after


def test_logged_in_user_visiting_login_is_sent_on(client, ref):
    login(client, "viewer")
    resp = client.get("/login?next=/people", follow_redirects=False)
    assert resp.headers["location"] == "/people"


def test_logout_requires_post_with_csrf_and_ends_session(client, ref):
    token = login(client, "viewer")
    assert client.post("/logout").status_code == 403
    assert (
        client.post("/logout", data={"csrf_token": token}, follow_redirects=False).status_code
        == 303
    )
    assert client.get("/", follow_redirects=False).status_code == 303


def test_deactivated_user_is_signed_out_on_next_request(client, ref, db):
    login(client, "tech")
    ref.tech.is_active = False
    db.commit()
    assert client.get("/", follow_redirects=False).status_code == 303


def test_inactive_user_cannot_log_in(client, ref, db):
    ref.viewer.is_active = False
    db.commit()
    token = csrf_from(client.get("/login").text)
    resp = client.post(
        "/login", data={"username": "viewer", "password": PASSWORDS["viewer"], "csrf_token": token}
    )
    assert resp.status_code == 401


def test_session_cookie_flags(engine, ref):
    from fastapi.testclient import TestClient

    from app import config
    from app.main import create_app

    settings = replace(config.settings, secret_key="k", session_cookie_secure=True)
    with TestClient(create_app(settings, engine=engine), base_url="https://testserver") as c:
        resp = c.get("/login")
        cookie = resp.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "secure" in cookie


def test_security_headers(client, ref):
    resp = client.get("/login")
    assert "script-src 'self'" in resp.headers["content-security-policy"]
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_healthz_is_public(client):
    assert client.get("/healthz").json() == {"status": "ok"}


# ----------------------------------------------------------------- CSRF


def test_post_without_csrf_token_is_rejected(client, ref):
    login(client, "tech")
    resp = client.post("/people", data={"full_name": "No Token"})
    assert resp.status_code == 403
    assert "CSRF" in resp.text


def test_post_with_wrong_csrf_token_is_rejected(client, ref):
    login(client, "tech")
    resp = client.post("/people", data={"full_name": "Bad", "csrf_token": "forged"})
    assert resp.status_code == 403


def test_csrf_header_is_accepted_for_htmx(client, ref, db):
    token = login(client, "tech")
    resp = client.post(
        "/people",
        data={"full_name": "Via Header"},
        headers={"X-CSRF-Token": token},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert db.scalar(select(Person).where(Person.full_name == "Via Header"))


def test_login_form_itself_needs_csrf(client, ref):
    resp = client.post("/login", data={"username": "admin", "password": PASSWORDS["admin"]})
    assert resp.status_code == 403


# ----------------------------------------------------------------- roles


READ_PAGES = [
    "/",
    "/assets",
    "/people",
    "/alerts",
    "/audits",
    "/audit-log",
    "/export.csv",
    "/labels",
]


@pytest.mark.parametrize("path", READ_PAGES)
def test_viewer_can_read_everything(client, ref, path):
    login(client, "viewer")
    assert client.get(path).status_code == 200


@pytest.mark.parametrize("path", ["/assets/new", "/import"])
def test_viewer_cannot_open_write_pages(client, ref, path):
    login(client, "viewer")
    assert client.get(path).status_code == 403


def test_viewer_cannot_create_assets(client, ref, db):
    token = login(client, "viewer")
    resp = client.post(
        "/assets/new",
        data={
            "csrf_token": token,
            "tag": "X1",
            "asset_type_id": ref.laptop.id,
            "location_id": ref.ns.id,
        },
    )
    assert resp.status_code == 403
    assert db.scalar(select(Asset)) is None


@pytest.mark.parametrize("path", ["/admin/users", "/admin/types"])
def test_technician_cannot_open_admin_pages(client, ref, path):
    login(client, "tech")
    assert client.get(path).status_code == 403


def test_viewer_does_not_see_write_buttons(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    login(client, "viewer")
    html = client.get("/assets/NS-LT-0001").text
    assert "Check out" not in html
    assert ">Edit<" not in html


# ----------------------------------------------------------------- asset workflows


def test_technician_creates_and_edits_an_asset(client, ref, db):
    token = login(client, "tech")
    form = {
        "csrf_token": token,
        "tag": " ns-lt-0099 ",
        "serial": "ABC123",
        "asset_type_id": str(ref.laptop.id),
        "location_id": str(ref.ns.id),
        "department_id": str(ref.er.id),
        "purchase_date": "2025-03-01",
        "purchase_cost": "$1,150.00",
        "warranty_end": "2028-03-01",
        "make": "Dell",
        "model": "Latitude",
        "notes": "",
    }
    resp = client.post("/assets/new", data=form, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/assets/NS-LT-0099"
    asset = db.scalar(select(Asset).where(Asset.tag == "NS-LT-0099"))
    assert asset.purchase_cost_cents == 115_000

    form.update(tag="NS-LT-0099", model="Latitude 7450")
    resp = client.post("/assets/NS-LT-0099/edit", data=form, follow_redirects=False)
    assert resp.status_code == 303
    page = client.get("/assets/NS-LT-0099").text
    assert "Latitude 7450" in page
    assert "model: Latitude -&gt; Latitude 7450" in page  # change history, escaped


def test_create_form_shows_field_errors(client, ref):
    token = login(client, "tech")
    resp = client.post(
        "/assets/new",
        data={
            "csrf_token": token,
            "tag": "",
            "purchase_date": "2999-01-01",
            "purchase_cost": "lots",
        },
    )
    assert resp.status_code == 422
    assert "Fix the highlighted fields." in resp.text
    assert "Cannot be in the future." in resp.text
    assert "Enter an amount like 1299.99." in resp.text


def test_duplicate_tag_shows_form_error(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    token = login(client, "tech")
    resp = client.post(
        "/assets/new",
        data={
            "csrf_token": token,
            "tag": "NS-LT-0001",
            "asset_type_id": ref.laptop.id,
            "location_id": ref.ns.id,
        },
    )
    assert resp.status_code == 422
    assert "already in use" in resp.text


def test_check_out_check_in_via_http(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    token = login(client, "tech")
    client.post(
        "/assets/NS-LT-0001/checkout",
        data={"csrf_token": token, "person_id": ref.alice.id, "note": "loaner"},
    )
    page = client.get("/assets/NS-LT-0001").text
    assert "checked out to Alice Example" in page
    assert "assigned_person_id: (empty) -&gt; Alice Example" in page  # id shown as a name
    client.post("/assets/NS-LT-0001/checkin", data={"csrf_token": token})
    db.expire_all()
    assert db.scalar(select(Asset.status)) == "in_stock"


def test_check_out_errors_are_flashed(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    token = login(client, "tech")
    assert (
        client.post(
            "/assets/NS-LT-0001/checkout", data={"csrf_token": token, "person_id": 999}
        ).status_code
        == 400
    )
    resp = client.post("/assets/NS-LT-0001/checkin", data={"csrf_token": token})
    assert "Asset is not checked out." in resp.text


def test_invalid_transition_is_flashed_not_applied(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    token = login(client, "tech")
    resp = client.post(
        "/assets/NS-LT-0001/status", data={"csrf_token": token, "target": "deployed"}
    )
    assert "Deploying requires an assignee" in resp.text
    assert (
        client.post(
            "/assets/NS-LT-0001/status", data={"csrf_token": token, "target": "bogus"}
        ).status_code
        == 400
    )


def test_only_admin_can_record_disposal(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    token = login(client, "tech")
    client.post("/assets/NS-LT-0001/status", data={"csrf_token": token, "target": "retired"})
    dispose = {
        "target": "disposed",
        "wipe_method": "nist_800_88_purge",
        "disposal_reference": "CERT-77",
    }
    assert (
        client.post("/assets/NS-LT-0001/status", data={"csrf_token": token, **dispose}).status_code
        == 403
    )

    token = login(client, "admin")
    resp = client.post("/assets/NS-LT-0001/status", data={"csrf_token": token, **dispose})
    assert "is now disposed" in resp.text
    assert "CERT-77" in resp.text


def test_unknown_asset_is_404(client, ref):
    login(client, "viewer")
    assert client.get("/assets/NOPE-1").status_code == 404
    assert client.get("/assets/id/999").status_code == 404


def test_asset_by_id_redirects_to_tag(client, ref, db):
    asset = svc.create_asset(db, ref.tech, asset_data(ref))
    login(client, "viewer")
    resp = client.get(f"/assets/id/{asset.id}", follow_redirects=False)
    assert resp.headers["location"] == "/assets/NS-LT-0001"


def test_asset_list_htmx_returns_fragment(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    svc.create_asset(db, ref.tech, asset_data(ref, "WG-LT-0001", location_id=ref.wg.id))
    login(client, "viewer")
    resp = client.get(f"/assets?location={ref.wg.id}", headers={"HX-Request": "true"})
    assert "<html" not in resp.text
    assert "WG-LT-0001" in resp.text and "NS-LT-0001" not in resp.text
    assert "1 asset(s)" in resp.text


def test_label_contains_qr_svg_with_asset_url(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    login(client, "viewer")
    resp = client.get("/assets/NS-LT-0001/label")
    assert "<svg" in resp.text and "NS-LT-0001" in resp.text


def test_export_csv(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref, notes="=cmd|' /C calc'!A0"))
    login(client, "viewer")
    resp = client.get("/export.csv")
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers["content-disposition"]
    lines = resp.text.splitlines()
    assert lines[0].startswith("tag,serial,type,make,model,location,department")
    assert lines[1].startswith("NS-LT-0001,SN-NS-LT-0001,laptop,Dell")
    assert ",1299.99," in lines[1]
    assert "'=cmd" in lines[1]  # formula injection neutralized


# ----------------------------------------------------------------- import


def upload(client, token, text, name="assets.csv"):
    return client.post(
        "/import/preview",
        data={"csrf_token": token},
        files={"file": (name, text.encode(), "text/csv")},
    )


def test_import_preview_then_commit(client, ref, db):
    token = login(client, "tech")
    csv_text = "tag,type,location,purchase_cost\nIMP-1,laptop,NS,100\nIMP-2,Monitor,wg,\n"
    resp = upload(client, token, csv_text)
    assert "2 row(s)" in resp.text and "0 problem(s)" in resp.text
    assert db.scalar(select(Asset)) is None  # preview saves nothing

    hidden = csrf_from(resp.text)
    resp = client.post("/import/commit", data={"csrf_token": hidden, "csv_text": csv_text})
    assert "Imported 2 asset(s)." in resp.text
    assert {a.tag for a in db.scalars(select(Asset))} == {"IMP-1", "IMP-2"}
    assert db.scalar(select(AuditLog).where(AuditLog.action == "import")) is not None


def test_import_preview_lists_row_errors_and_offers_no_commit(client, ref):
    token = login(client, "tech")
    resp = upload(client, token, "tag,type,location\nA,laptop,NS\nB,toaster,NS\n")
    assert "1 problem(s)" in resp.text
    assert "Unknown type &#39;toaster&#39;." in resp.text
    assert "/import/commit" not in resp.text


def test_import_commit_revalidates_tampered_payload(client, ref, db):
    token = login(client, "tech")
    resp = client.post(
        "/import/commit", data={"csrf_token": token, "csv_text": "tag,type,location\nA,nope,NS\n"}
    )
    assert "nothing was imported" in resp.text
    assert db.scalar(select(Asset)) is None


def test_import_accepts_windows_1252_files(client, ref, db):
    token = login(client, "tech")
    raw = "tag,type,location,notes\nA1,laptop,NS,Café desk\n".encode("cp1252")
    resp = client.post(
        "/import/preview", data={"csrf_token": token}, files={"file": ("a.csv", raw, "text/csv")}
    )
    assert "0 problem(s)" in resp.text and "Café" in resp.text


def test_import_rejects_oversized_upload(client, ref, app):
    app.state.settings = replace(app.state.settings, max_upload_bytes=50)
    token = login(client, "tech")
    resp = upload(client, token, "tag,type,location\n" + "A,laptop,NS\n" * 20)
    assert resp.status_code == 413


# ----------------------------------------------------------------- people, audits, admin


def test_people_flow(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    svc.check_out(db, ref.tech, svc.get_by_tag(db, "NS-LT-0001"), ref.alice)
    token = login(client, "tech")
    resp = client.post(
        f"/people/{ref.alice.id}/left", data={"csrf_token": token, "left_on": "2026-05-01"}
    )
    assert "marked as left" in resp.text
    alerts_page = client.get("/alerts").text
    assert "NS-LT-0001" in alerts_page and "2026-05-01" in alerts_page
    bad = client.post(f"/people/{ref.bob.id}/left", data={"csrf_token": token, "left_on": "soon"})
    assert "YYYY-MM-DD" in bad.text
    assert client.get("/people/999").status_code == 404


def test_create_person_errors_are_flashed(client, ref):
    token = login(client, "tech")
    resp = client.post("/people", data={"csrf_token": token, "full_name": "", "email": "x"})
    assert "Name is required." in resp.text


def test_inventory_audit_via_htmx(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    svc.create_asset(db, ref.tech, asset_data(ref, "NS-LT-0002"))
    token = login(client, "tech")
    resp = client.post(
        "/audits", data={"csrf_token": token, "location_id": ref.ns.id}, follow_redirects=False
    )
    audit_url = resp.headers["location"]

    frag = client.post(
        f"{audit_url}/scan",
        data={"tag": "ns-lt-0001"},
        headers={"HX-Request": "true", "X-CSRF-Token": token},
    )
    assert "<html" not in frag.text
    assert "Marked as found" in frag.text
    assert "50%" in frag.text
    frag = client.post(
        f"{audit_url}/scan",
        data={"tag": "MYSTERY"},
        headers={"HX-Request": "true", "X-CSRF-Token": token},
    )
    assert "No asset has this tag." in frag.text
    frag = client.post(
        f"{audit_url}/scan", data={"tag": ""}, headers={"HX-Request": "true", "X-CSRF-Token": token}
    )
    assert "Enter a tag" in frag.text

    # Non-HTMX fallback works too.
    resp = client.post(f"{audit_url}/scan", data={"csrf_token": token, "tag": "NS-LT-0002"})
    assert "NS-LT-0002: Expected here" in resp.text

    resp = client.post(f"{audit_url}/complete", data={"csrf_token": token})
    assert "Audit closed: 2 found, 0 missing, 1 unexpected." in resp.text
    resp = client.post(f"{audit_url}/complete", data={"csrf_token": token})
    assert "already closed" in resp.text

    resp = client.post("/audits", data={"csrf_token": token, "location_id": ref.ns.id})
    assert resp.status_code == 200  # new audit allowed once the previous one is closed
    assert len(db.scalars(select(InventoryAudit)).all()) == 2
    assert client.post("/audits", data={"csrf_token": token, "location_id": 999}).status_code == 400
    assert client.get("/audits/999").status_code == 404


def test_second_open_audit_for_location_is_flashed(client, ref):
    token = login(client, "tech")
    client.post("/audits", data={"csrf_token": token, "location_id": ref.ns.id})
    resp = client.post("/audits", data={"csrf_token": token, "location_id": ref.ns.id})
    assert "already open" in resp.text


def test_admin_manages_users(client, ref, db):
    token = login(client, "admin")
    resp = client.post(
        "/admin/users",
        data={
            "csrf_token": token,
            "username": "newtech",
            "password": "long-password-1",
            "role": "technician",
        },
    )
    assert "Created newtech (technician)." in resp.text
    resp = client.post(
        "/admin/users",
        data={"csrf_token": token, "username": "newtech", "password": "short", "role": "viewer"},
    )
    assert "taken" in resp.text and "at least 10" in resp.text
    assert (
        client.post(
            "/admin/users",
            data={
                "csrf_token": token,
                "username": "x",
                "password": "long-password-1",
                "role": "superuser",
            },
        ).status_code
        == 400
    )

    new = db.scalar(select(User).where(User.username == "newtech"))
    resp = client.post(f"/admin/users/{new.id}", data={"csrf_token": token, "role": "viewer"})
    assert "Updated newtech." in resp.text
    db.refresh(new)
    assert new.role == "viewer" and new.is_active is False

    resp = client.post(
        f"/admin/users/{ref.admin.id}",
        data={"csrf_token": token, "role": "viewer", "is_active": "1"},
    )
    assert "cannot demote or deactivate your own account" in resp.text
    assert (
        client.post("/admin/users/999", data={"csrf_token": token, "role": "viewer"}).status_code
        == 404
    )
    entry = db.scalar(
        select(AuditLog).where(AuditLog.entity_type == "user", AuditLog.action == "update")
    )
    assert "password_hash" not in entry.changes


def test_admin_sets_refresh_age(client, ref, db):
    token = login(client, "admin")
    resp = client.post(
        f"/admin/types/{ref.laptop.id}", data={"csrf_token": token, "refresh_years": "3"}
    )
    assert "Laptop: refresh every 3 years." in resp.text
    resp = client.post(
        f"/admin/types/{ref.laptop.id}", data={"csrf_token": token, "refresh_years": "0"}
    )
    assert "between 1 and 15" in resp.text
    assert (
        client.post(
            "/admin/types/999", data={"csrf_token": token, "refresh_years": "3"}
        ).status_code
        == 404
    )


def test_audit_log_page_filters(client, ref, db):
    svc.create_asset(db, ref.tech, asset_data(ref))
    login(client, "viewer")
    html = client.get("/audit-log?entity=asset").text
    assert "Created NS-LT-0001" in html
    html = client.get("/audit-log?entity=user").text
    assert "Created NS-LT-0001" not in html
    assert client.get("/audit-log?entity=bogus&page=0").status_code == 200
