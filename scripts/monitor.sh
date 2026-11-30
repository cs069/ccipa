#!/usr/bin/env bash
# Health check for cron: API readiness through Nginx, Celery worker, disk space, TLS expiry.
# Prints problems and exits 1; posts them to ALERT_WEBHOOK_URL (Slack/Discord/Teams-style
# JSON {"text": ...}) when that is set in .env.
# Cron: */5 * * * * cd /opt/ccipa && scripts/monitor.sh >> /var/log/ccipa-monitor.log 2>&1
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

env_value() { grep -E "^$1=" .env 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '"'"'"; }
DOMAIN="${DOMAIN:-$(env_value DOMAIN)}"
WEBHOOK="${ALERT_WEBHOOK_URL:-$(env_value ALERT_WEBHOOK_URL)}"
DISK_LIMIT="${DISK_LIMIT_PERCENT:-85}"
problems=()

if [[ -n "$DOMAIN" ]]; then
  url="https://$DOMAIN/health/ready"
else
  url="http://127.0.0.1:8000/health/ready"
fi
if ! curl -fsS --max-time 10 "$url" | grep -q '"database":"up"'; then
  problems+=("API not ready at $url")
fi

if ! docker compose exec -T worker celery -A app.tasks.celery_app inspect ping --timeout 10 > /dev/null 2>&1; then
  problems+=("Celery worker did not answer ping")
fi
if [[ -z "$(docker compose ps -q --status running beat 2>/dev/null)" ]]; then
  problems+=("Celery beat is not running (no scheduled pipeline)")
fi

used="$(df -P /var/lib/docker 2>/dev/null | awk 'NR==2 {gsub("%","",$5); print $5}')"
if [[ -n "$used" && "$used" -ge "$DISK_LIMIT" ]]; then
  problems+=("Docker disk ${used}% full (limit ${DISK_LIMIT}%)")
fi

if [[ -n "$DOMAIN" ]]; then
  expiry="$(echo | openssl s_client -servername "$DOMAIN" -connect "$DOMAIN:443" 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)"
  if [[ -z "$expiry" ]]; then
    problems+=("Could not read the TLS certificate for $DOMAIN")
  elif (( $(date -d "$expiry" +%s) - $(date +%s) < 14 * 86400 )); then
    problems+=("TLS certificate for $DOMAIN expires $expiry (renewal is failing?)")
  fi
fi

if (( ${#problems[@]} == 0 )); then
  echo "$(date -Is) ok"
  exit 0
fi
message="CCIPA on ${DOMAIN:-$(hostname)}: $(IFS='; '; echo "${problems[*]}")"
echo "$(date -Is) $message"
if [[ -n "$WEBHOOK" ]]; then
  payload="$(python3 -c 'import json,sys; print(json.dumps({"text": sys.argv[1]}))' "$message")"
  curl -fsS --max-time 10 -H 'Content-Type: application/json' -d "$payload" "$WEBHOOK" > /dev/null || true
fi
exit 1
