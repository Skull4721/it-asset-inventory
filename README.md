# IT Asset Inventory

[![CI](https://github.com/Skull4721/it-asset-inventory/actions/workflows/ci.yml/badge.svg)](https://github.com/Skull4721/it-asset-inventory/actions/workflows/ci.yml)

A web app for a small IT team to track every laptop, desktop, printer, monitor, phone and network device from purchase to disposal. It is built around a three-site veterinary group (an emergency hospital and two clinics), but nothing in it is specific to that.

![Dashboard](docs/dashboard.png)

## The problem

Small organizations usually track hardware in a spreadsheet. That works until it doesn't:

- Nobody notices a laptop is still assigned to someone who left three weeks ago.
- Warranties lapse a week before the device fails.
- "Disposed" means "it went in the e-waste bin", with no record of whether the drive was wiped. That is a real data-protection problem for a clinic holding client and payment records.
- A yearly walk-through finds devices nobody can account for, and there is no record of who changed what.

This app gives IT staff one place for all of that, with rules that stop the common mistakes and a change log that cannot be quietly edited.

## Features

| Area | What it does |
|---|---|
| **Assets** | Tag, serial, type, make/model, location, department (cost center), purchase date and cost, warranty end, assignee, status, notes. Live search and filters (HTMX). |
| **Lifecycle** | A state machine: `in_stock → deployed → in_repair → deployed … → retired → disposed`. Invalid moves are rejected with a reason. Disposal needs a data-wipe method (NIST 800-88 Clear/Purge, crypto erase, physical destruction, or "no storage media") and a certificate/reference number, and only admins can record it. |
| **Check-out / check-in** | Each asset has at most one current assignee, enforced by a partial unique index in the database. Full assignment history per asset and per person. |
| **Change log** | Append-only. Every change stores a field-level diff (`status: in_stock -> deployed`). Updates and deletes are blocked in the ORM *and* by a database trigger. |
| **Alerts** | Warranties ending in 30/60/90 days; hardware past its refresh age (per type, e.g. laptops 4 years, editable by admins); hardware still assigned to people who left; assets not seen in a physical audit for over a year. |
| **Inventory audit mode** | Start an audit for a location, scan QR codes or type tags, and see found / missing / unexpected (misplaced or unknown) in real time. Closing the audit updates each scanned asset's "last seen" date. |
| **CSV import / export** | Upload → preview with row-level errors (line numbers, every problem per row) → commit. All-or-nothing, and re-validated on commit. Export uses the same columns, so files round-trip, and neutralizes spreadsheet formula injection. |
| **Labels** | Printable 2.25" × 1.25" labels with a QR code that opens the asset page. Single label or a sheet per location/type. |
| **Dashboard** | Counts by status, type and location; purchase value by department; hardware age distribution. |
| **Auth and roles** | `viewer` (read-only), `technician` (day-to-day changes), `admin` (users, refresh policy, disposals). scrypt password hashes, signed session cookies (HttpOnly, SameSite=Lax, Secure when enabled), CSRF tokens on every form and HTMX request, strict Content-Security-Policy. |

| Asset page with history | Inventory audit in progress |
|---|---|
| ![Asset detail](docs/asset-detail.png) | ![Inventory audit](docs/inventory-audit.png) |

![Alerts](docs/alerts.png)

## Architecture

```mermaid
flowchart LR
    Browser["Browser<br/>Jinja HTML + HTMX"] -->|forms, hx-post + CSRF| Web
    subgraph App["FastAPI app"]
        Web["app/web/*<br/>routes, auth, roles, CSRF"] --> Services["app/services/*<br/>use cases + audit log writes"]
        Services --> Domain["app/domain/*<br/>pure rules: lifecycle, CSV validation,<br/>diffing, reconciliation, money/dates"]
        Services --> Models["app/models.py<br/>SQLAlchemy 2 ORM"]
    end
    Models --> DB[("PostgreSQL<br/>(SQLite for quick local runs)")]
    Alembic["Alembic migrations<br/>+ append-only trigger"] --> DB
    CLI["python -m app<br/>init-db / seed / demo / create-user"] --> Services
```

The layers have one job each:

- **`app/domain/`** is pure Python: no database, no HTTP. The lifecycle rules, CSV validation, audit diffing, inventory reconciliation, password hashing and date/money helpers live here, so most of the business logic is tested with plain function calls.
- **`app/services/`** are the only functions that write to the database. Each one runs a use case as one transaction and records an audit-log entry for it. Alert queries take `today` as an argument, so tests control the clock.
- **`app/web/`** routes are thin: parse input, check role and CSRF, call a service, render a template.

```
app/
  domain/      lifecycle.py, csv_rules.py, audit_diff.py, reconcile.py, security.py, values.py, asset_form.py
  services/    assets.py, people.py, alerts.py, dashboard.py, inventory.py, csv_io.py, users.py, labels.py, reference.py, audit.py
  web/         auth.py, assets.py, people.py, inventory.py, data.py, reports.py, admin.py, deps.py
  templates/   Jinja templates (HTMX partials start with "_")
  static/      style.css, app.js, htmx.min.js (vendored, no CDN)
  models.py, db.py, config.py, cli.py, seed.py, main.py
migrations/    Alembic (initial schema + append-only trigger)
tests/         253 tests, run against SQLite locally and PostgreSQL in CI
```

## Run it locally

You need Python 3.12 or newer. PostgreSQL is optional for a first look: by default the app uses a local SQLite file.

**Mac / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app demo          # create tables + load demo data (about 150 assets)
uvicorn app.main:create_app --factory --reload
```

**Windows (PowerShell)**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m app demo
uvicorn app.main:create_app --factory --reload
```

Open http://localhost:8000 and sign in with one of the demo accounts the seed prints:

| Username | Password | Role |
|---|---|---|
| `admin` | `admin-demo-pass` | admin |
| `tech` | `tech-demo-pass` | technician |
| `viewer` | `viewer-demo-pass` | viewer |

These passwords are for a local demo only. Do not load demo data into a database you expose to anyone.

Things to try: open **Alerts** and check in a laptop from someone who left; retire an old device and (as admin) record its disposal; continue the open audit at Riverside and type `RV-LT-0001`; upload a CSV with a mistake in it on the **Import** page; print a label sheet from **Assets → Print labels**.

### Using PostgreSQL

```bash
createdb it_asset_inventory   # or create it in pgAdmin
# in .env:
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/it_asset_inventory
python -m app demo            # or: python -m app init-db  (empty schema, no demo data)
python -m app create-user yourname --role admin
```

For anything beyond your own machine: set a long random `SECRET_KEY`, serve over HTTPS, and set `SESSION_COOKIE_SECURE=true`.

## Testing

```bash
pip install -r requirements-dev.txt
pytest                         # SQLite in memory, about 10 seconds
pytest --cov                   # with coverage
ruff check . && ruff format --check .
```

To run the same suite against PostgreSQL (CI does this), point `TEST_DATABASE_URL` at an empty database you don't mind being wiped. The schema is then built by the real Alembic migration, so the append-only trigger and constraints are tested too:

```bash
TEST_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/it_asset_inventory_test pytest
```

What is covered:

- **State machine:** every allowed and every disallowed transition (parametrized over all status pairs), assignee rules, disposal requirements.
- **CSV validation edge cases:** Excel BOM, CRLF, quoted newlines, blank lines with correct line numbers, missing/duplicate/unknown columns, wrong field counts, malformed quoting, duplicate tags and serials inside the file and against the database, bad dates, US date format, future purchase dates, warranty before purchase, bad amounts, statuses that need a workflow, row limits, and formula injection on export.
- **Alert queries with a fixed "today":** 30/60/90-day boundaries (day 0, 30, 31, 90, 91), leap-day refresh cut-offs, per-type refresh policy changes, departed assignees, never-audited assets.
- **Auth and roles through the HTTP client:** login redirects, no open redirects, identical errors for wrong user/password, CSRF on every POST (form field and HTMX header), viewer/technician/admin permissions, deactivated users, cookie flags, security headers.
- **Audit diffing and immutability:** field-level diffs, normalization, password fields never logged, and UPDATE/DELETE on `audit_log` failing at the database.
- **Seed and CLI:** the demo seed runs through the real services and its invariants are checked.

Latest local run: 253 tests passed on both SQLite and PostgreSQL 16; line coverage 98%.

## Tech stack

| Area | Tools |
|---|---|
| Language | Python 3.12+ |
| Web | FastAPI, Uvicorn, Jinja2, signed-cookie sessions (itsdangerous) |
| Database | SQLAlchemy 2 with PostgreSQL or SQLite, Alembic migrations |
| Extras | QR code asset labels (qrcode), CSV import and export |
| Quality | pytest + coverage, Ruff |
| CI | GitHub Actions against PostgreSQL and SQLite |

## What CI checks

Every push and pull request runs [GitHub Actions](.github/workflows/ci.yml):

- **Lint**: Ruff lint; Ruff format
- **Test postgres**: Migrations apply, match the models, and roll back; Tests against PostgreSQL (with coverage gate)
- **Test sqlite**: Tests against SQLite; Demo data loads on a fresh database

## Design decisions and trade-offs

- **FastAPI + Jinja + a little HTMX, not a SPA.** IT staff need forms and tables that work on a clinic workstation and a phone. Server rendering keeps it to one deployable and lets the CSP forbid inline scripts entirely. HTMX handles live search and the scan box. Without JavaScript, both still work as normal forms.
- **Rules live in two places on purpose.** The lifecycle state machine in Python gives users clear error messages; CHECK constraints and a partial unique index in the database guarantee the important invariants (deployed ⇒ has assignee, disposed ⇒ wipe record, one open assignment per asset) even if someone writes SQL by hand or a future code path forgets a check.
- **Append-only audit log at two levels.** An ORM hook stops the app from modifying entries; a PostgreSQL trigger (and SQLite triggers) stops everyone else. `TRUNCATE` is deliberately not blocked, since it needs table-owner rights and is what archival jobs and the test suite use.
- **Money as integer cents.** Exact sums on both PostgreSQL and SQLite, no float rounding in "value by department".
- **CSV import is all-or-nothing and re-validated on commit.** A partial import is harder to clean up than a rejected one. The preview is stateless (the file text is posted back), so it is re-checked against current data when committed rather than trusted.
- **Disposal is admin-only and needs evidence.** Getting rid of a device that held client records is the riskiest step in the lifecycle, so it records how the data was destroyed and the recycler's certificate number.
- **Inventory audits snapshot the expected list when they start.** Moving or deploying assets during a multi-day count doesn't change what the auditor is checking against.
- **stdlib scrypt for passwords.** No native crypto dependency to install on Windows. Cost parameters are stored with each hash, so they can be raised later without breaking existing logins.
- **Not Django.** A related help desk project already uses Django; this one shows the same problems solved with SQLAlchemy 2, Alembic and FastAPI dependency injection.

## Limitations

- No login rate limiting or account lockout yet. Put it behind a reverse proxy with rate limits, or add it before exposing it to the internet.
- Users are local accounts. There is no SSO (Microsoft Entra ID / Google Workspace), which most organizations would want.
- Sessions are signed cookies. Logging out clears the cookie, but a stolen cookie stays valid until it expires (8 hours); server-side sessions would allow revocation.
- Seeded history is created in one run, so all demo change-log timestamps fall within the same minute.
- The audit log records who changed what, but there is no UI to export it or to keep it under a retention policy.
- Labels are laid out for one label size. Printer-specific templates (Dymo, Zebra ZPL) aren't included.
- No API. Everything goes through the HTML UI and CSV.

## Ideas for later

- SSO via OIDC, with roles mapped from directory groups.
- Pull device facts (serial, model, last check-in) from Intune, Jamf or an RMM agent, and flag differences from the records.
- Email or Teams digest of new alerts each Monday.
- Link assets to help desk tickets (the companion help desk project) so repair history sits on the asset page.
- Depreciation schedules per type for the finance team.
- A JSON API with tokens, for scripts and the scanner app.

## License

MIT. See [LICENSE](LICENSE).
