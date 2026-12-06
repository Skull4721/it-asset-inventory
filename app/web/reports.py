"""Dashboard, alerts and the audit log viewer (read-only, any signed-in role)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app import config
from app.db import get_db
from app.models import User
from app.services import alerts, dashboard, reference
from app.services import audit as audit_log
from app.web.deps import render, require_viewer

router = APIRouter()

ENTITY_TYPES = ("asset", "person", "inventory_audit", "user", "asset_type")


@router.get("/")
def home(request: Request, user: User = Depends(require_viewer), db: Session = Depends(get_db)):
    today = config.today()
    board = dashboard.build(db, today)
    report = alerts.build_report(db, today)
    return render(request, "dashboard.html", {"board": board, "report": report}, user=user)


@router.get("/alerts")
def alerts_page(
    request: Request, user: User = Depends(require_viewer), db: Session = Depends(get_db)
):
    report = alerts.build_report(db, config.today())
    return render(request, "alerts.html", {"report": report}, user=user)


@router.get("/audit-log")
def audit_log_page(
    request: Request,
    entity: str = "",
    page: int = 1,
    user: User = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    per_page = 50
    page = max(page, 1)
    entity = entity if entity in ENTITY_TYPES else ""
    entries = audit_log.recent(
        db, entity_type=entity or None, limit=per_page + 1, offset=(page - 1) * per_page
    )
    return render(
        request,
        "audit_log.html",
        {
            "entries": entries[:per_page],
            "has_next": len(entries) > per_page,
            "page": page,
            "entity": entity,
            "entity_types": ENTITY_TYPES,
            "labels": reference.fk_labels(db),
        },
        user=user,
    )
