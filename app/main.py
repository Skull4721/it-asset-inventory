"""FastAPI application factory."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine
from starlette.middleware.sessions import SessionMiddleware

from app import config
from app.config import Settings
from app.db import make_engine, make_sessionmaker
from app.web import admin, assets, auth, data, inventory, people, reports
from app.web.deps import LoginRequired, login_redirect_url, render

STATIC_DIR = Path(__file__).resolve().parent / "static"

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
)


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or config.settings
    engine = engine or make_engine(settings.database_url)

    app = FastAPI(title="IT Asset Inventory", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = make_sessionmaker(engine)

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="aim_session",
        max_age=8 * 60 * 60,  # one working shift
        same_site="lax",
        https_only=settings.session_cookie_secure,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response: Response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired):
        if request.headers.get("hx-request") == "true":
            # HTMX would swap the login page into a fragment; tell it to navigate instead.
            return Response(status_code=401, headers={"HX-Redirect": login_redirect_url("/")})
        return RedirectResponse(login_redirect_url(exc.next_path), status_code=303)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException):
        if exc.status_code in (403, 404, 400, 413):
            return render(
                request,
                "error.html",
                {"code": exc.status_code, "detail": exc.detail},
                status_code=exc.status_code,
            )
        return Response(str(exc.detail), status_code=exc.status_code)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    for module in (auth, reports, assets, people, inventory, data, admin):
        app.include_router(module.router)
    return app
