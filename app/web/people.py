"""People pages: list, add, detail with assignment history, record a departure."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app import config
from app.db import get_db
from app.models import Person, User
from app.services import ServiceError, reference
from app.services import audit as audit_log
from app.services import people as people_service
from app.web.deps import flash, render, require_technician, require_viewer, verify_csrf

router = APIRouter()


def _opt_int(raw: str) -> int | None:
    return int(raw) if raw.isdigit() else None


@router.get("/people")
def people_list(
    request: Request, user: User = Depends(require_viewer), db: Session = Depends(get_db)
):
    return render(
        request,
        "people/list.html",
        {
            "people": people_service.list_people(db),
            "departments": reference.departments(db),
            "locations": reference.locations(db),
        },
        user=user,
    )


@router.post("/people", dependencies=[Depends(verify_csrf)])
def people_create(
    request: Request,
    full_name: str = Form(""),
    email: str = Form(""),
    department_id: str = Form(""),
    location_id: str = Form(""),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    try:
        person = people_service.create_person(
            db,
            user,
            full_name=full_name[:120],
            email=email,
            department_id=_opt_int(department_id),
            location_id=_opt_int(location_id),
        )
        flash(request, f"Added {person.full_name}.", "success")
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse("/people", status_code=303)


def _get_person(db: Session, person_id: int) -> Person:
    person = db.get(Person, person_id)
    if person is None:
        raise HTTPException(status_code=404, detail="Person not found.")
    return person


@router.get("/people/{person_id}")
def person_detail(
    request: Request,
    person_id: int,
    user: User = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    person = _get_person(db, person_id)
    return render(
        request,
        "people/detail.html",
        {
            "person": person,
            "assets": people_service.current_assets(db, person.id),
            "assignments": people_service.assignment_history(db, person.id),
            "history": audit_log.history(db, "person", person.id),
        },
        user=user,
    )


@router.post("/people/{person_id}/left", dependencies=[Depends(verify_csrf)])
def person_left(
    request: Request,
    person_id: int,
    left_on: str = Form(""),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    person = _get_person(db, person_id)
    try:
        day = date.fromisoformat(left_on) if left_on else config.today()
    except ValueError:
        flash(request, "Enter the leaving date as YYYY-MM-DD.", "error")
        return RedirectResponse(f"/people/{person.id}", status_code=303)
    try:
        people_service.mark_left(db, user, person, day)
        flash(
            request,
            f"{person.full_name} marked as left. Recover their hardware from the alerts page.",
            "success",
        )
    except ServiceError as exc:
        flash(request, " ".join(exc.errors), "error")
    return RedirectResponse(f"/people/{person.id}", status_code=303)
