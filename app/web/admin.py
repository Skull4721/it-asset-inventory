"""Admin-only pages: user accounts and per-type refresh policy."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.domain.security import Role
from app.models import AssetType, User
from app.services import ServiceError, reference
from app.services import users as user_service
from app.web.deps import flash, render, require_admin, verify_csrf

router = APIRouter(prefix="/admin")


def _role(raw: str) -> Role:
    try:
        return Role(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Unknown role.") from exc


@router.get("/users")
def users_page(
    request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    return render(request, "admin/users.html", {"users": user_service.list_users(db)}, user=user)


@router.post("/users", dependencies=[Depends(verify_csrf)])
def users_create(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    role: str = Form("viewer"),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        created = user_service.create_user(db, user, username, password, _role(role))
        flash(request, f"Created {created.username} ({created.role}).", "success")
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/users/{user_id}", dependencies=[Depends(verify_csrf)])
def users_update(
    request: Request,
    user_id: int,
    role: str = Form(...),
    is_active: str = Form(""),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    try:
        user_service.update_user(db, user, target, role=_role(role), is_active=bool(is_active))
        flash(request, f"Updated {target.username}.", "success")
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse("/admin/users", status_code=303)


@router.get("/types")
def types_page(
    request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    return render(request, "admin/types.html", {"types": reference.asset_types(db)}, user=user)


@router.post("/types/{type_id}", dependencies=[Depends(verify_csrf)])
def types_update(
    request: Request,
    type_id: int,
    refresh_years: int = Form(...),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    asset_type = db.get(AssetType, type_id)
    if asset_type is None:
        raise HTTPException(status_code=404, detail="Asset type not found.")
    try:
        reference.set_refresh_years(db, user, asset_type, refresh_years)
        flash(request, f"{asset_type.name}: refresh every {refresh_years} years.", "success")
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse("/admin/types", status_code=303)
