"""Physical inventory audit mode: start, scan (HTMX), review, close."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app import config
from app.db import get_db
from app.models import Asset, InventoryAudit, Location, User
from app.services import ServiceError, reference
from app.services import inventory as inventory_service
from app.web.deps import flash, render, require_technician, require_viewer, verify_csrf

router = APIRouter()


def _get_audit(db: Session, audit_id: int) -> InventoryAudit:
    audit = db.get(InventoryAudit, audit_id)
    if audit is None:
        raise HTTPException(status_code=404, detail="Audit not found.")
    return audit


@router.get("/audits")
def audits_list(
    request: Request, user: User = Depends(require_viewer), db: Session = Depends(get_db)
):
    return render(
        request,
        "inventory/list.html",
        {"audits": inventory_service.list_audits(db), "locations": reference.locations(db)},
        user=user,
    )


@router.post("/audits", dependencies=[Depends(verify_csrf)])
def audit_start(
    request: Request,
    location_id: int = Form(...),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    location = db.get(Location, location_id)
    if location is None:
        raise HTTPException(status_code=400, detail="Unknown location.")
    try:
        audit = inventory_service.start(db, user, location)
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
        return RedirectResponse("/audits", status_code=303)
    return RedirectResponse(f"/audits/{audit.id}", status_code=303)


def _detail_context(db: Session, audit: InventoryAudit) -> dict:
    rec = inventory_service.results(db, audit)
    lookup_tags = rec.missing + rec.misplaced + rec.found
    by_tag = (
        {
            a.tag: a
            for a in db.scalars(
                select(Asset)
                .where(Asset.tag.in_(lookup_tags))
                .options(
                    joinedload(Asset.asset_type),
                    joinedload(Asset.location),
                    joinedload(Asset.assigned_person),
                )
            ).unique()
        }
        if lookup_tags
        else {}
    )
    return {"audit": audit, "rec": rec, "by_tag": by_tag}


@router.get("/audits/{audit_id}")
def audit_detail(
    request: Request,
    audit_id: int,
    user: User = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    audit = _get_audit(db, audit_id)
    return render(request, "inventory/detail.html", _detail_context(db, audit), user=user)


@router.post("/audits/{audit_id}/scan", dependencies=[Depends(verify_csrf)])
def audit_scan(
    request: Request,
    audit_id: int,
    tag: str = Form(""),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    audit = _get_audit(db, audit_id)
    outcome, error = None, None
    try:
        outcome = inventory_service.scan(db, user, audit, tag)
    except ServiceError as exc:
        error = " ".join(exc.errors)
    if request.headers.get("hx-request") == "true":
        ctx = _detail_context(db, audit) | {"outcome": outcome, "error": error}
        return render(request, "inventory/_scan_panel.html", ctx, user=user)
    if error:
        flash(request, error, "error")
    elif outcome:
        flash(request, f"{outcome.tag}: {outcome.message}", "info")
    return RedirectResponse(f"/audits/{audit.id}", status_code=303)


@router.post("/audits/{audit_id}/complete", dependencies=[Depends(verify_csrf)])
def audit_complete(
    request: Request,
    audit_id: int,
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    audit = _get_audit(db, audit_id)
    try:
        rec = inventory_service.complete(db, user, audit, config.today())
        flash(
            request,
            f"Audit closed: {len(rec.found)} found, {len(rec.missing)} missing, "
            f"{len(rec.unexpected)} unexpected.",
            "success",
        )
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse(f"/audits/{audit.id}", status_code=303)
