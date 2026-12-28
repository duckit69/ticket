#!/usr/bin/env bash
# Create the production settings file (.env) with fresh random secrets.
# Run once on the machine that hosts the app; never commit .env.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then
  echo ".env already exists: nothing changed." >&2
  exit 1
fi
secret() { python3 -c "import secrets; print(secrets.token_urlsafe($1))"; }
HOST="${1:-tickets.tradifoot.local}"
cat > .env <<ENV
DJANGO_SECRET_KEY=$(secret 50)
DJANGO_ALLOWED_HOSTS=$HOST,localhost
DJANGO_CSRF_TRUSTED_ORIGINS=https://$HOST
POSTGRES_PASSWORD=$(secret 24)
LOG_LEVEL=INFO
# plain "docker compose ..." then also starts the HTTPS proxy (Caddy)
COMPOSE_PROFILES=https
ENV
chmod 600 .env
echo ".env written for https://$HOST"
