"""CSV import (upload -> preview -> commit) and CSV export."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app import config
from app.db import get_db
from app.domain.csv_rules import COLUMNS, REQUIRED_COLUMNS
from app.models import User
from app.services import ServiceError, csv_io, reference
from app.web.deps import flash, render, require_technician, require_viewer, verify_csrf

router = APIRouter()


def _import_context(db: Session) -> dict:
    return {
        "columns": COLUMNS,
        "required": REQUIRED_COLUMNS,
        "types": reference.asset_types(db),
        "locations": reference.locations(db),
        "departments": reference.departments(db),
        "preview": None,
        "csv_text": "",
    }


@router.get("/import")
def import_form(
    request: Request, user: User = Depends(require_technician), db: Session = Depends(get_db)
):
    return render(request, "import.html", _import_context(db), user=user)


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):  # Excel on Windows often saves as cp1252
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise HTTPException(status_code=400, detail="Could not read the file as text.")


@router.post("/import/preview", dependencies=[Depends(verify_csrf)])
async def import_preview(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    limit = request.app.state.settings.max_upload_bytes
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail=f"File is larger than {limit // 1000} KB.")
    text = _decode(raw)
    preview = csv_io.preview(db, text, config.today())
    ctx = _import_context(db) | {"preview": preview, "csv_text": text, "filename": file.filename}
    return render(request, "import.html", ctx, user=user)


@router.post("/import/commit", dependencies=[Depends(verify_csrf)])
def import_commit(
    request: Request,
    csv_text: str = Form(...),
    user: User = Depends(require_technician),
    db: Session = Depends(get_db),
):
    if len(csv_text.encode()) > request.app.state.settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Import is too large.")
    try:
        count = csv_io.commit(db, user, csv_text, config.today())
    except ServiceError as exc:
        flash(
            request, " ".join(exc.errors) + " Upload the file again to see the problems.", "error"
        )
        return RedirectResponse("/import", status_code=303)
    flash(request, f"Imported {count} asset(s).", "success")
    return RedirectResponse("/assets", status_code=303)


@router.get("/export.csv")
def export_csv(user: User = Depends(require_viewer), db: Session = Depends(get_db)):
    filename = f"assets-{config.today().isoformat()}.csv"
    return Response(
        csv_io.export_csv(db),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
