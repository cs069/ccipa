#!/usr/bin/env bash
# Restores a backup made by scripts/backup.sh. Stops the app containers while restoring.
# Usage: scripts/restore.sh /var/backups/ccipa/ccipa-<stamp>.dump [/var/backups/ccipa/ccipa-media-<stamp>.tar.gz]
# This REPLACES the current database (and media files when an archive is given).
set -euo pipefail
cd "$(dirname "$0")/.."

DB_FILE="${1:?usage: scripts/restore.sh <db.dump> [media.tar.gz]}"
MEDIA_FILE="${2:-}"
test -s "$DB_FILE"
[[ -z "$MEDIA_FILE" ]] || tar -tzf "$MEDIA_FILE" > /dev/null

read -r -p "This replaces the live CCIPA database. Type RESTORE to continue: " answer
[[ "$answer" == "RESTORE" ]] || { echo "Cancelled."; exit 1; }

docker compose stop beat worker api
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < "$DB_FILE"
if [[ -n "$MEDIA_FILE" ]]; then
  docker compose run --rm --no-deps -T --entrypoint sh api -c 'find /app/storage -mindepth 1 -delete && tar -C /app/storage -xzf -' < "$MEDIA_FILE"
fi
docker compose up -d
echo "Restore finished. Check https://<your domain>/app/ and the audit log."
