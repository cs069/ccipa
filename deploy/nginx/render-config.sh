#!/bin/sh
# Writes /etc/nginx/conf.d/default.conf for ${DOMAIN}: the HTTPS config once a certificate
# exists, the ACME-only bootstrap config before that. Reloads nginx when it is running.
# Runs at container start (from /docker-entrypoint.d) and from scripts/init_letsencrypt.sh.
set -eu
: "${DOMAIN:?DOMAIN must be set}"
case "$DOMAIN" in
  *[!A-Za-z0-9.-]*|'') echo "render-config: invalid DOMAIN '$DOMAIN'" >&2; exit 1 ;;
esac

TEMPLATES=/etc/ccipa-nginx
OUT=/etc/nginx/conf.d/default.conf
if [ -s "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]; then
  template="$TEMPLATES/ccipa-https.conf.template"
else
  template="$TEMPLATES/ccipa-http.conf.template"
fi
# shellcheck disable=SC2016  # literal: envsubst's list of variables to substitute
envsubst '${DOMAIN}' < "$template" > "$OUT.new"
mv "$OUT.new" "$OUT"
echo "render-config: using $(basename "$template") for $DOMAIN"

if [ -s /var/run/nginx.pid ] && kill -0 "$(cat /var/run/nginx.pid)" 2>/dev/null; then
  nginx -t && nginx -s reload
fi
