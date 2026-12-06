"""Shared web plumbing: templates, auth/role dependencies, CSRF, flash messages."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app import config
from app.db import get_db
from app.domain.audit_diff import describe
from app.domain.lifecycle import Status, WipeMethod
from app.domain.security import Role, csrf_matches, new_csrf_token
from app.domain.values import format_cents
from app.models import User

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["money"] = format_cents
templates.env.filters["describe_changes"] = describe


def _dig(obj: Any, path: str) -> Any:
    """Follow a dotted attribute path in templates; None-safe ("assigned_person.left_on")."""
    for part in path.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return ""
    return obj


templates.env.filters["dig"] = _dig
templates.env.globals["Status"] = Status
templates.env.globals["WipeMethod"] = WipeMethod
templates.env.globals["Role"] = Role

SESSION_USER_KEY = "uid"
SESSION_CSRF_KEY = "csrf"


class LoginRequired(Exception):  # noqa: N818 - control-flow signal, handled in main.py
    def __init__(self, next_path: str) -> None:
        self.next_path = next_path


def csrf_token(request: Request) -> str:
    token = request.session.get(SESSION_CSRF_KEY)
    if not token:
        token = new_csrf_token()
        request.session[SESSION_CSRF_KEY] = token
    return token


async def verify_csrf(request: Request) -> None:
    """Dependency for every state-changing route. Accepts a form field or an HTMX header."""
    submitted = request.headers.get("x-csrf-token")
    if not submitted:
        form = await request.form()
        value = form.get("csrf_token")
        submitted = value if isinstance(value, str) else None
    if not csrf_matches(request.session.get(SESSION_CSRF_KEY), submitted):
        raise HTTPException(
            status_code=403, detail="Invalid or missing CSRF token. Reload the page."
        )


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    uid = request.session.get(SESSION_USER_KEY)
    if not isinstance(uid, int):
        return None
    user = db.get(User, uid)
    if user is None or not user.is_active:
        request.session.pop(SESSION_USER_KEY, None)
        return None
    return user


def current_user(request: Request, user: User | None = Depends(optional_user)) -> User:
    if user is None:
        path = request.url.path
        if request.url.query:
            path += "?" + request.url.query
        raise LoginRequired(path)
    return user


def require(role: Role):
    """Dependency factory: the signed-in user must hold at least ``role``."""

    def _dep(user: User = Depends(current_user)) -> User:
        if not user.role_enum.at_least(role):
            raise HTTPException(status_code=403, detail=f"This action needs the {role.value} role.")
        return user

    return _dep


require_viewer = require(Role.VIEWER)
require_technician = require(Role.TECHNICIAN)
require_admin = require(Role.ADMIN)


def safe_next(target: str | None) -> str:
    """Only allow local redirects after login (no open redirect to another site)."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


def login_redirect_url(next_path: str) -> str:
    return "/login?next=" + quote(next_path, safe="/")


def flash(request: Request, message: str, level: str = "info") -> None:
    request.session.setdefault("flash", []).append([level, message])


def render(
    request: Request,
    template: str,
    context: dict[str, Any] | None = None,
    *,
    user: User | None = None,
    status_code: int = 200,
):
    ctx: dict[str, Any] = {
        "user": user,
        "csrf_token": csrf_token(request),
        "flashes": request.session.pop("flash", []),
        "today": config.today(),
        "is_htmx": request.headers.get("hx-request") == "true",
    }
    ctx.update(context or {})
    return templates.TemplateResponse(request, template, ctx, status_code=status_code)
