"""Asset pages: list/search, detail, create/edit, lifecycle actions, labels."""

from __future__ import annotations

from math import ceil

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app import config
from app.db import get_db
from app.domain.asset_form import validate_asset_form
from app.domain.lifecycle import Status, TransitionError, allowed_targets
from app.domain.security import Role
from app.domain.values import format_cents
from app.models import Asset, Person, User
from app.services import ServiceError, labels, reference
from app.services import assets as asset_service
from app.services import audit as audit_log
from app.services import people as people_service
from app.web.deps import flash, render, require_technician, require_viewer, verify_csrf

router = APIRouter()
PER_PAGE = 50


async def form_dict(request: Request) -> dict[str, str]:
    form = await request.form()
    return {k: v for k, v in form.items() if isinstance(v, str)}


def _int(value: str | None) -> int | None:
    return int(value) if value and value.isdigit() else None


def _get_asset(db: Session, tag: str) -> Asset:
    asset = asset_service.get_by_tag(db, tag)
    if asset is None:
        raise HTTPException(status_code=404, detail=f"No asset with tag {tag}.")
    return asset


def _choices(db: Session) -> dict:
    return {
        "types": reference.asset_types(db),
        "locations": reference.locations(db),
        "departments": reference.departments(db),
    }


@router.get("/assets")
def list_assets(
    request: Request,
    q: str = "",
    status: str = "",
    type: str = "",
    location: str = "",
    department: str = "",
    page: int = 1,
    user: User = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    status = status if status in {s.value for s in Status} else ""
    filt = asset_service.AssetFilter(
        q=q[:100],
        status=status,
        asset_type_id=_int(type),
        location_id=_int(location),
        department_id=_int(department),
    )
    page = max(page, 1)
    items, total = asset_service.search(db, filt, page=page, per_page=PER_PAGE)
    ctx = {
        "assets": items,
        "total": total,
        "page": page,
        "pages": max(ceil(total / PER_PAGE), 1),
        "filters": {
            "q": q,
            "status": status,
            "type": type,
            "location": location,
            "department": department,
        },
        **_choices(db),
    }
    template = (
        "assets/_table.html" if request.headers.get("hx-request") == "true" else "assets/list.html"
    )
    return render(request, template, ctx, user=user)


@router.get("/assets/new")
def new_asset_form(
    request: Request, user: User = Depends(require_technician), db: Session = Depends(get_db)
):
    return render(
        request,
        "assets/form.html",
        {"asset": None, "form": {}, "errors": {}, **_choices(db)},
        user=user,
    )


@router.post("/assets/new", dependencies=[Depends(verify_csrf)])
def create_asset(
    request: Request,
    form: dict[str, str] = Depends(form_dict),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    result = validate_asset_form(form, config.today())
    errors = dict(result.errors)
    if result.ok:
        try:
            asset = asset_service.create_asset(db, user, result.data)
        except ServiceError as exc:
            errors["__all__"] = " ".join(exc.errors)
        else:
            flash(request, f"Created {asset.tag}.", "success")
            return RedirectResponse(f"/assets/{asset.tag}", status_code=303)
    return render(
        request,
        "assets/form.html",
        {"asset": None, "form": form, "errors": errors, **_choices(db)},
        user=user,
        status_code=422,
    )


@router.get("/assets/id/{asset_id}")
def asset_by_id(asset_id: int, user: User = Depends(require_viewer), db: Session = Depends(get_db)):
    asset = db.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found.")
    return RedirectResponse(f"/assets/{asset.tag}", status_code=303)


def _button_targets(targets: list[Status], *, has_assignee: bool) -> list[Status]:
    """Statuses offered as plain buttons. Deploying without an assignee goes through
    check-out, returning to stock with one goes through check-in, and disposal has its own form.
    """
    out = []
    for t in targets:
        if t == Status.DISPOSED:
            continue
        if t == Status.DEPLOYED and not has_assignee:
            continue
        if t in (Status.IN_STOCK, Status.RETIRED) and has_assignee:
            continue
        out.append(t)
    return out


@router.get("/assets/{tag}")
def asset_detail(
    request: Request, tag: str, user: User = Depends(require_viewer), db: Session = Depends(get_db)
):
    asset = _get_asset(db, tag)
    targets = sorted(allowed_targets(asset.status_enum), key=lambda s: list(Status).index(s))
    return render(
        request,
        "assets/detail.html",
        {
            "asset": asset,
            "targets": _button_targets(targets, has_assignee=asset.assigned_person_id is not None),
            "can_dispose": Status.DISPOSED in targets,
            "people": people_service.list_people(db, include_left=False),
            "assignments": asset_service.assignment_history(db, asset.id),
            "history": audit_log.history(db, "asset", asset.id),
            "labels": reference.fk_labels(db),
        },
        user=user,
    )


@router.get("/assets/{tag}/edit")
def edit_asset_form(
    request: Request,
    tag: str,
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    asset = _get_asset(db, tag)
    form = {
        "tag": asset.tag,
        "serial": asset.serial or "",
        "asset_type_id": str(asset.asset_type_id),
        "make": asset.make or "",
        "model": asset.model or "",
        "location_id": str(asset.location_id),
        "department_id": str(asset.department_id or ""),
        "purchase_date": asset.purchase_date.isoformat() if asset.purchase_date else "",
        "purchase_cost": format_cents(asset.purchase_cost_cents).lstrip("$").replace(",", ""),
        "warranty_end": asset.warranty_end.isoformat() if asset.warranty_end else "",
        "notes": asset.notes or "",
    }
    return render(
        request,
        "assets/form.html",
        {"asset": asset, "form": form, "errors": {}, **_choices(db)},
        user=user,
    )


@router.post("/assets/{tag}/edit", dependencies=[Depends(verify_csrf)])
def edit_asset(
    request: Request,
    tag: str,
    form: dict[str, str] = Depends(form_dict),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    asset = _get_asset(db, tag)
    result = validate_asset_form(form, config.today())
    errors = dict(result.errors)
    if result.ok:
        try:
            asset_service.update_asset(db, user, asset, result.data)
        except ServiceError as exc:
            errors["__all__"] = " ".join(exc.errors)
        else:
            flash(request, f"Saved {asset.tag}.", "success")
            return RedirectResponse(f"/assets/{asset.tag}", status_code=303)
    return render(
        request,
        "assets/form.html",
        {"asset": asset, "form": form, "errors": errors, **_choices(db)},
        user=user,
        status_code=422,
    )


@router.post("/assets/{tag}/checkout", dependencies=[Depends(verify_csrf)])
def checkout(
    request: Request,
    tag: str,
    person_id: int = Form(...),
    note: str = Form(""),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    asset = _get_asset(db, tag)
    person = db.get(Person, person_id)
    if person is None:
        raise HTTPException(status_code=400, detail="Unknown person.")
    try:
        asset_service.check_out(db, user, asset, person, note)
        flash(request, f"{asset.tag} checked out to {person.full_name}.", "success")
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse(f"/assets/{asset.tag}", status_code=303)


@router.post("/assets/{tag}/checkin", dependencies=[Depends(verify_csrf)])
def checkin(
    request: Request,
    tag: str,
    note: str = Form(""),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    asset = _get_asset(db, tag)
    try:
        asset_service.check_in(db, user, asset, note)
        flash(request, f"{asset.tag} checked in.", "success")
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse(f"/assets/{asset.tag}", status_code=303)


@router.post("/assets/{tag}/status", dependencies=[Depends(verify_csrf)])
def change_status(
    request: Request,
    tag: str,
    target: str = Form(...),
    note: str = Form(""),
    wipe_method: str = Form(""),
    disposal_reference: str = Form(""),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    asset = _get_asset(db, tag)
    try:
        target_status = Status(target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Unknown status.") from exc
    if target_status == Status.DISPOSED and not user.role_enum.at_least(Role.ADMIN):
        raise HTTPException(status_code=403, detail="Only admins can record a disposal.")
    try:
        asset_service.change_status(
            db,
            user,
            asset,
            target_status,
            today=config.today(),
            wipe_method=wipe_method or None,
            disposal_reference=disposal_reference or None,
            note=note[:100] or None,
        )
        flash(request, f"{asset.tag} is now {target_status.label.lower()}.", "success")
    except TransitionError as exc:
        flash(request, " ".join(exc.errors), "error")
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse(f"/assets/{asset.tag}", status_code=303)


@router.get("/assets/{tag}/label")
def asset_label(
    request: Request, tag: str, user: User = Depends(require_viewer), db: Session = Depends(get_db)
):
    asset = _get_asset(db, tag)
    base = request.app.state.settings.base_url
    items = [(asset, labels.qr_svg(labels.asset_url(base, asset.tag)))]
    return render(
        request, "labels.html", {"items": items, "title": f"Label {asset.tag}"}, user=user
    )


@router.get("/labels")
def label_sheet(
    request: Request,
    location: str = "",
    type: str = "",
    user: User = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Asset)
        .where(Asset.status != Status.DISPOSED.value)
        .options(joinedload(Asset.asset_type), joinedload(Asset.location))
        .order_by(Asset.tag)
        .limit(200)
    )
    if _int(location):
        stmt = stmt.where(Asset.location_id == _int(location))
    if _int(type):
        stmt = stmt.where(Asset.asset_type_id == _int(type))
    base = request.app.state.settings.base_url
    items = [(a, labels.qr_svg(labels.asset_url(base, a.tag))) for a in db.scalars(stmt).unique()]
    return render(request, "labels.html", {"items": items, "title": "Label sheet"}, user=user)
