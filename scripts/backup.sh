#!/usr/bin/env bash
# Nightly backup of everything CCIPA needs to recover: the PostgreSQL database and the
# media/evidence volume (licence evidence, source media, renders). Verifies both archives.
# Usage: scripts/backup.sh [backup_dir]
# Cron:  30 2 * * * cd /opt/ccipa && scripts/backup.sh /var/backups/ccipa >> /var/log/ccipa-backup.log 2>&1
# Copy the backup directory off the server too (rclone, restic, S3...): a backup on the same disk
# does not survive losing the VPS.
set -euo pipefail
cd "$(dirname "$0")/.."

BACKUP_DIR="${1:-/var/backups/ccipa}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
SKIP_MEDIA="${SKIP_MEDIA:-false}"
umask 077
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DB_FILE="$BACKUP_DIR/ccipa-$STAMP.dump"
MEDIA_FILE="$BACKUP_DIR/ccipa-media-$STAMP.tar.gz"

docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$DB_FILE"
test -s "$DB_FILE"
docker compose exec -T postgres pg_restore --list < "$DB_FILE" > /dev/null
echo "Database backup written: $DB_FILE"

if [[ "$SKIP_MEDIA" != "true" ]]; then
  docker compose exec -T api tar -C /app/storage -czf - . > "$MEDIA_FILE"
  test -s "$MEDIA_FILE"
  tar -tzf "$MEDIA_FILE" > /dev/null
  echo "Media backup written: $MEDIA_FILE"
fi

# Prune old backups (only files matching our own naming patterns).
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'ccipa-*.dump' -o -name 'ccipa-media-*.tar.gz' \) \
  -mtime +"$RETENTION_DAYS" -print0 | xargs -0 --no-run-if-empty rm -f --
