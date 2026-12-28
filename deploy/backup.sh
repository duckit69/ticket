#!/usr/bin/env bash
# Copy of the database and the ticket files into backups/ (14 days kept).
# Run daily (cron on Ubuntu, or by hand on the laptop). Copy backups/ to the second disk.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p backups
day=$(date +%Y-%m-%d)
docker compose exec -T db pg_dump -U tickets tickets | gzip > "backups/db-$day.sql.gz"
docker compose exec -T web tar czf - -C /app media > "backups/media-$day.tar.gz"
find backups -name 'db-*.sql.gz' -mtime +14 -delete
find backups -name 'media-*.tar.gz' -mtime +14 -delete
echo "Backup done: backups/db-$day.sql.gz, backups/media-$day.tar.gz"
