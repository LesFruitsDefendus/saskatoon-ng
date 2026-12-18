#!/usr/bin/env bash
# Dump the database to backups/<date>-<label>.sql.gz and drop dumps older than 30 days.
# Usage: ./backup.sh [label]
set -euo pipefail

cd "$(dirname "$0")"
mkdir -p backups
out="backups/$(date +%F-%H%M%S)-${1:-manual}.sql.gz"
docker compose exec -T db sh -c \
  'exec mysqldump --single-transaction --routines --set-gtid-purged=OFF -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' \
  | gzip > "$out" || { rm -f "$out"; exit 1; }
find backups -name '*.sql.gz' -mtime +30 -delete
echo "$out"
