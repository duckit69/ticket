# Tradifoot Tickets

Ticket and workflow service between Tradifoot **stores** and **departments**.

- Stores (through their manager) and departments send tickets to departments, stores or people.
- A ticket waits in a **queue**; one person **claims** it and works on it.
- Known processes (onboarding, offboarding, equipment request, Cegid account) follow **processes** that
  department managers edit in the web app (Gestion → Démarches);
  other tickets are **general** and the creator chooses where they go (one after another or all at once).
- A step can be **sent back**; the creator **confirms** when it is done (auto-close after 7 days).
- The creator always sees **where** the ticket is, never **who** has it.
- Every change is an **event**: full history, KPIs later, and a feed for other apps.
- Other apps use the versioned REST API `/api/v1` (JWT for people, API keys for apps, rate limits per tier).
- People work in the **web app** (French, Arabic, English): a kanban board per team, a ticket list with
  filters, "my requests", and a ticket page showing the route (e.g. RH → Informatique → RH → Magasin 011).
- Files on tickets: photos (straight from a phone camera), PDF and Office files, checked and private to the ticket.
- Department TVs show `/board/<team>/` in French, Arabic or English.
- Priorities, saved replies, a FAQ for stores, statistics for managers; pages update live.

| Read next | |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How it is built and why |
| [docs/API.md](docs/API.md) | How other apps use the API |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Server, CI/CD, backups |
| [docs/PILOT.md](docs/PILOT.md) | Pilot on the company network: laptop, then Ubuntu desktop |
| [docs/HUB_INTEGRATION.md](docs/HUB_INTEGRATION.md) | Adding it to the Tradifoot hub as a separate service |
| [AGENTS.md](AGENTS.md) | Short notes for coding agents |

## Run it on your PC (WSL)

```bash
sudo apt install gettext            # once, for the French/Arabic translations
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements/dev.txt
pre-commit install                  # ruff runs on every commit

export DJANGO_DEBUG=1               # SQLite + in-memory cache, no setup needed
python manage.py migrate
python manage.py compilemessages
python manage.py createsuperuser    # your super admin account (separate from your daily account)
python manage.py seed_templates     # onboarding, offboarding, equipment request
python manage.py runserver
```

Then open:

- http://localhost:8000/ – the web app (board, tickets, new ticket)
- http://localhost:8000/admin/ – teams, people, templates, API keys
- http://localhost:8000/api/docs/ – interactive API documentation
- http://localhost:8000/board/IT/ – a department TV board

To try it with realistic fake data (5 departments, 8 stores, 19 people, 23 tickets at every stage):

```bash
python manage.py seed_demo            # prints the demo logins; password Demo-2026!
python manage.py seed_demo --reset    # start the demo again from scratch
```

Only works with `DJANGO_DEBUG=1`, so it can never touch production.

Import teams and people from CSV instead of typing them (see the command's help for the columns):

```bash
python manage.py import_org --teams teams.csv --people people.csv
# the stores and their shared mailboxes, from one sheet with the Cegid codes filled in
python manage.py import_stores stores.csv --new-passwords passwords.csv
```

## Everyday commands

```bash
make test        # all tests (SQLite); CI runs them on PostgreSQL 16 + Redis
make lint        # ruff check + format check
make format      # fix formatting
make check       # what CI checks before deploying (migrations, security settings)
```

To run the tests on PostgreSQL like CI (this also runs the real concurrency tests):

```bash
DATABASE_URL=postgres://tickets:tickets@localhost:5432/tickets REDIS_URL=redis://localhost:6379/0 make test
```

## Where the code is

```
config/                 settings (all from environment variables), URLs
apps/accounts/          users, teams (departments + stores), memberships, API keys, rate tiers
apps/workflows/         templates, versions, steps, step forms
apps/tickets/
    models.py           Ticket, TicketStep, Comment, TicketEvent
    services.py         ★ every change to a ticket (start reading here)
    policies.py         who may do what
    queries.py          who sees which tickets
    views.py            REST API (thin: calls services.py)
    serializers.py      JSON shapes (full view vs creator's tracking view)
    idempotency.py      Idempotency-Key for safe retries
    board.py            TV page
apps/notifications/     in-app notifications
apps/web/               the web app: views call services.py, templates in templates/web/,
                        styles in static/web/app.css, icons from Lucide (ISC licence)
tests/                  one file per topic, readable as a specification
```

Rules for changes: business rules go in `services.py` / `policies.py`, never in views;
every change to a ticket must emit an event; add a test with every rule.
