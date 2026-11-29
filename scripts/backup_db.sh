#!/usr/bin/env bash
# Nightly PostgreSQL backup for the Docker Compose deployment.
# Usage: scripts/backup_db.sh [backup_dir]
# Cron example: 30 2 * * * /opt/ccipa/scripts/backup_db.sh /var/backups/ccipa
set -euo pipefail
cd "$(dirname "$0")/.."

BACKUP_DIR="${1:-/var/backups/ccipa}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$BACKUP_DIR/ccipa-$STAMP.dump"
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$FILE"

# Fail loudly if the dump is empty or unreadable.
test -s "$FILE"
docker compose exec -T postgres pg_restore --list < "$FILE" > /dev/null

# Prune old dumps (only files matching our own naming pattern).
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'ccipa-*.dump' -mtime +"$RETENTION_DAYS" -print0 \
  | xargs -0 --no-run-if-empty rm -f --
echo "Backup written: $FILE"
