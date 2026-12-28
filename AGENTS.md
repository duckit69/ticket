# Notes for coding agents

Tradifoot Tickets: ticket and workflow service between Tradifoot stores and departments (Django 5.2,
DRF, PostgreSQL 16, Redis, Docker Compose). French, Arabic (right-to-left) and English.

- **Adding it to the hub?** Read `docs/HUB_INTEGRATION.md` first. It runs as a separate service on its
  own host name; the hub links to it. Do not merge it into the hub's code or database.
- How it is built: `docs/ARCHITECTURE.md`. API: `docs/API.md` (OpenAPI at `/api/schema/`).
  Running it: `docs/DEPLOY.md`, `docs/PILOT.md`.
- Business rules live in `apps/tickets/services.py` (every change to a ticket) and
  `apps/tickets/policies.py` (who may do what). Change them only with the owner (Radouane, Tradifoot IT).
- Every user-facing string goes through `gettext`; after changing strings run
  `python manage.py makemessages -l fr -l ar` and translate both.
- Before proposing a change: `ruff check . && ruff format --check . && pytest -q` and
  `python manage.py makemigrations --check --dry-run`.
- Never read, copy or commit `.env`, `/import/`, `db.sqlite3`, `media/` or `/backups/`: they hold
  secrets and staff data.
