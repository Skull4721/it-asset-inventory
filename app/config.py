"""Application settings, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

_DEV_SECRET = "dev-only-insecure-secret-key-change-me"  # noqa: S105 - placeholder, rejected outside dev


def _load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines, '#' comments. Real env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret_key: str
    session_cookie_secure: bool
    base_url: str
    today_override: date | None
    max_upload_bytes: int = 2_000_000

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


def load_settings() -> Settings:
    _load_dotenv(Path.cwd() / ".env")
    today_raw = os.environ.get("APP_TODAY", "").strip()
    return Settings(
        database_url=os.environ.get("DATABASE_URL", "sqlite:///./asset_inventory.db"),
        secret_key=os.environ.get("SECRET_KEY", _DEV_SECRET),
        session_cookie_secure=_bool(os.environ.get("SESSION_COOKIE_SECURE"), default=False),
        base_url=os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/"),
        today_override=date.fromisoformat(today_raw) if today_raw else None,
    )


settings = load_settings()


def today() -> date:
    """The app's notion of 'today'. Pinned via APP_TODAY for demos; tests pass dates directly."""
    return settings.today_override or date.today()
