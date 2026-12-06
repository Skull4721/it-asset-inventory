"""Login and logout."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.domain.security import new_csrf_token
from app.models import User
from app.services import users as user_service
from app.web.deps import (
    SESSION_CSRF_KEY,
    SESSION_USER_KEY,
    optional_user,
    render,
    safe_next,
    verify_csrf,
)

router = APIRouter()


@router.get("/login")
def login_form(request: Request, next: str = "/", user: User | None = Depends(optional_user)):
    if user is not None:
        return RedirectResponse(safe_next(next), status_code=303)
    return render(request, "login.html", {"next": safe_next(next), "error": None})


@router.post("/login", dependencies=[Depends(verify_csrf)])
def login(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    next: str = Form("/"),
    db: Session = Depends(get_db),
):
    user = user_service.authenticate(db, username, password)
    if user is None:
        return render(
            request,
            "login.html",
            {"next": safe_next(next), "error": "Wrong username or password.", "username": username},
            status_code=401,
        )
    # Fresh session on login: drops anything set before authentication (session fixation)
    # and rotates the CSRF token.
    request.session.clear()
    request.session[SESSION_USER_KEY] = user.id
    request.session[SESSION_CSRF_KEY] = new_csrf_token()
    return RedirectResponse(safe_next(next), status_code=303)


@router.post("/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
