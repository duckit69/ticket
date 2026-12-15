# Deploying

## How a change reaches production

```
git push (branch) ──▶ pull request ──▶ CI: lint + tests on PostgreSQL 16/Redis + security check + image build
merge to main     ──▶ CI again, image pushed to ghcr.io/<owner>/tradifoot-tickets:<commit>
                  ──▶ Deploy workflow waits for your approval (GitHub "production" environment)
approve           ──▶ on the server: pull image, back up the database, migrate, restart, health check
                      (if /healthz fails, the previous image is started again)
```

Protect `main` (Settings → Branches): require a pull request and the CI checks `lint` and `test`.

## One-time setup

### GitHub
1. Create the repository and push this code (see below).
2. Settings → Environments → **production**: add yourself as *required reviewer*, then add the secrets:
   - `DEPLOY_HOST` – server address
   - `DEPLOY_USER` – SSH user on the server (member of the `docker` group)
   - `DEPLOY_SSH_KEY` – private key of a key pair made only for deploys
   - `DEPLOY_PATH` – folder on the server, e.g. `/opt/tradifoot-tickets`

### Server (Linux with Docker)
```bash
sudo mkdir -p /opt/tradifoot-tickets && cd /opt/tradifoot-tickets
# copy docker-compose.yml and .env.example from the repository, then:
cp .env.example .env && nano .env          # secret key, hosts, POSTGRES_PASSWORD
echo <github-token-with-read:packages> | docker login ghcr.io -u <github-user> --password-stdin
IMAGE=ghcr.io/<owner>/tradifoot-tickets:latest docker compose up -d db redis
IMAGE=ghcr.io/<owner>/tradifoot-tickets:latest docker compose run --rm web python manage.py migrate
IMAGE=ghcr.io/<owner>/tradifoot-tickets:latest docker compose run --rm web python manage.py createsuperuser
IMAGE=ghcr.io/<owner>/tradifoot-tickets:latest docker compose run --rm web python manage.py seed_templates
IMAGE=ghcr.io/<owner>/tradifoot-tickets:latest docker compose up -d
curl http://localhost:8000/healthz         # {"status": "ok"}
```

Put a reverse proxy with HTTPS in front (Caddy, nginx or IIS/ARR on the company network) that forwards to
port 8000 and sets `X-Forwarded-Proto`. Without HTTPS, set `DJANGO_SSL_REDIRECT=0` (testing only).

### First push
```bash
git remote add origin git@github.com:<owner>/tradifoot-tickets.git
git push -u origin main
```

## Backups

The deploy job dumps the database to `backups/` before every migration. Add a daily dump on the server too:
```cron
30 2 * * * cd /opt/tradifoot-tickets && docker compose exec -T db pg_dump -U tickets tickets | gzip > backups/daily-$(date +\%a).sql.gz
```
Restore: `gunzip -c backups/<file>.sql.gz | docker compose exec -T db psql -U tickets tickets`

Ticket files live in the `media` Docker volume. Back them up with the database:
```cron
45 2 * * 0 cd /opt/tradifoot-tickets && docker compose exec -T web tar czf - -C /app media > backups/media-weekly.tar.gz
```
Uploads are limited to 10 MB per file (`MAX_UPLOAD_MB`). If a reverse proxy sits in front, let it accept
requests of at least 110 MB (nginx: `client_max_body_size 110m;`), since 10 files can be sent at once.

## Rolling back

GitHub → Actions → Deploy → *Run workflow* with the commit to go back to.
If that version needs an older database (a migration was not reversible), restore the backup taken before the bad deploy.

## Hourly job

The `scheduler` container runs `close_resolved_tickets` every hour: closes resolved tickets not confirmed
after 7 days and removes old idempotency keys.
