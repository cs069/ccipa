#!/usr/bin/env bash
# Obtains the first Let's Encrypt certificate for $DOMAIN and switches Nginx to HTTPS.
# Run once on the server after `docker compose up -d` (with COMPOSE_FILE set, see docs/DEPLOYMENT.md).
# Usage: scripts/init_letsencrypt.sh [--staging]
#   --staging  use Let's Encrypt's staging CA first (no rate limits; browsers will not trust it)
set -euo pipefail
cd "$(dirname "$0")/.."

env_value() { grep -E "^$1=" .env | tail -n1 | cut -d= -f2- | tr -d '"'"'"; }
DOMAIN="${DOMAIN:-$(env_value DOMAIN)}"
EMAIL="${LETSENCRYPT_EMAIL:-$(env_value LETSENCRYPT_EMAIL)}"
[[ -n "$DOMAIN" ]] || { echo "Set DOMAIN in .env" >&2; exit 1; }
[[ -n "$EMAIL" ]] || { echo "Set LETSENCRYPT_EMAIL in .env (expiry notices go there)" >&2; exit 1; }

STAGING=()
if [[ "${1:-}" == "--staging" ]]; then STAGING=(--staging); fi

echo "Checking that http://$DOMAIN reaches this server..."
docker compose up -d nginx certbot
sleep 3
code="$(curl -s -o /dev/null -w '%{http_code}' "http://$DOMAIN/.well-known/acme-challenge/ping" || true)"
if [[ "$code" != "404" ]]; then
  echo "http://$DOMAIN did not answer from Nginx (got '$code'). Check the DNS A record and that ports 80 and 443 are open." >&2
  exit 1
fi

docker compose run --rm --entrypoint certbot certbot certonly \
  --webroot -w /var/www/certbot \
  -d "$DOMAIN" --email "$EMAIL" \
  --agree-tos --no-eff-email --non-interactive --keep-until-expiring "${STAGING[@]}"

docker compose exec nginx /etc/ccipa-nginx/render-config.sh
echo "HTTPS is ready: https://$DOMAIN/app/"
