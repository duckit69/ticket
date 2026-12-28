# Adding Tradifoot Tickets to the hub

**Proposal: the ticket system runs as its own service, next to the hub.** The hub links to it; the
two do not share code or a database. How the hub links and signs people in is for the hub team to
decide; this page says what the ticket system offers and what it expects.

Owner of the ticket system: Radouane (Tradifoot IT). Ask him before changing anything listed under
"Ask first".

## Why a separate service

- It has its own release cycle, tests (`pytest`) and database (PostgreSQL 16 + Redis).
- Its rules are self-contained: who sees a ticket, confidential processes, store shared accounts,
  TV accounts, retention (closed tickets hidden after 4 days, deleted after 1 year).
- Merging it into the hub would tie every change in one to a release of the other.

## Running it

Docker Compose, from the repository root (details: `docs/DEPLOY.md`, `docs/PILOT.md`):

```bash
cp .env.example .env          # or: bash deploy/make-env.sh (random secrets)
docker compose up -d --build
docker compose run --rm web python manage.py migrate
docker compose run --rm web python manage.py createsuperuser
```

| Service | What |
|---|---|
| `web` | Django + gunicorn on port 8000, published on 127.0.0.1 only (`PORT` in `.env`) |
| `db` | PostgreSQL 16, volume `pgdata` |
| `redis` | rate limits and cache |
| `scheduler` | hourly job: auto-close, archive, delete after a year |
| `caddy` | optional reverse proxy (profile `https`, `deploy/Caddyfile`) |

Put the hub's reverse proxy (or Caddy) in front of `web`. Settings that must match the address
people use (in `.env`):

```
DJANGO_ALLOWED_HOSTS=tickets.tradifoot.local
DJANGO_CSRF_TRUSTED_ORIGINS=https://tickets.tradifoot.local
DJANGO_HTTPS=1        # 0 only for a plain-http test
```

Health check: `GET /healthz` → 200.

## Constraints for linking

- **Its own host name** (e.g. `tickets.tradifoot.local`), not a sub-path of the hub (`/hub/tickets/`):
  URLs and static files assume the site root.
- **Not inside an iframe**: the app sends `X-Frame-Options: DENY` (clickjacking protection). Open it
  in the same tab or a new tab.
- Languages: French (default), Arabic (right-to-left), English, chosen by the browser or the
  `django_language` cookie.

## Sign-in today, and where single sign-on fits

Today people sign in at `/accounts/login/` with a username and password; the session is a Django
cookie on the ticket system's host. Accounts are managed in the app (People page `/people/` for HR,
`import_staff` / `import_stores` commands). Each account has `email` and `employee_id` (staff
number), which are the natural keys to match a hub user.

What the hub team should know before choosing a single sign-on method:

- **Do not create accounts automatically from the hub.** HR decides who has an account and in which
  department; an unknown person should get a clear "ask HR" message.
- **Stores use one shared account per store** (the store mailbox, e.g. `skechers.bez`); every ticket
  from a store asks "Demandé par (nom)". A hub user who is a store worker maps to their store's
  account, not to a personal one.
- **TV accounts** (role viewer) are locked to `/board/<team>/`; they should never come through the hub.
- **Temporary passwords**: `User.must_change_password` sends people to "Choisissez votre mot de
  passe" (`apps/accounts/middleware.py`). Someone arriving signed in from the hub should skip that.
- Super admins are separate accounts; do not map hub admins to them automatically.

Where code goes in this repository: sign-in views in `apps/accounts/views.py` and `config/urls.py`
(`/accounts/...`), the forced password change in `apps/accounts/middleware.py`, users in
`apps/accounts/models.py`. A started (unfinished, untested) signed hand-off link exists on the branch
`wip/hub-sign-on`: a short-lived HS256 JWT from the hub (`iss`, `aud`, `iat`, `exp`, `jti` used once,
`email`, optional `employee_id`) opened at `/accounts/hub/?token=…&next=…`. Use it, change it, or
replace it with OpenID Connect if the hub is an identity provider; it is not on `main` and not in
production.

A "Back to the hub" link in the account menu is a one-line addition in `templates/web/base.html`.

## Showing ticket data in the hub (optional)

REST API under `/api/v1/` (OpenAPI at `/api/schema/`, docs in `docs/API.md`):

- **Server to server**: a super admin creates an *API client* in the admin (`/admin/`); the key is
  shown once. `Authorization: Api-Key <prefix>.<secret>`. The client acts as its service user, limited
  by scopes `tickets:read`, `tickets:write`, `events:read`.
- **Event feed** `GET /api/v1/events/?after=<id>` for counters or notifications in the hub.
- Rate limits per user or key: 60/min standard, 600/min high (set on the user or the key).
- Browser calls from the hub's pages need `CORS_ALLOWED_ORIGINS=https://<hub>` in `.env`.

For "my open tickets" on the hub tile, prefer the hub's server calling the API for the signed-in
person over exposing a key in the browser.

## Ask first

- Permissions (`apps/tickets/policies.py`), confidential processes, retention settings, the store
  rule (stores send only to departments), the People page rights.
- Anything that changes the database schema: add a migration in this repository, never edit tables
  from the hub.

## Never

- Commit or share `.env`, `/import/` (staff lists, temporary passwords), `db.sqlite3`, `media/`,
  `/backups/`. They are in `.gitignore`.
- Put passwords in tickets or forms.

## Checks before a change is merged

```bash
ruff check . && ruff format --check .
pytest -q
python manage.py makemigrations --check --dry-run
```
