#!/usr/bin/env bash
# Database-only backup. Kept for existing cron entries; scripts/backup.sh also backs up media.
set -euo pipefail
SKIP_MEDIA=true exec "$(dirname "$0")/backup.sh" "$@"
