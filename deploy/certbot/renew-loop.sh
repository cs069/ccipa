#!/bin/sh
# Twice-daily renewal check. Nginx reloads on its own schedule to pick up new certificates.
trap 'exit 0' TERM INT
while :; do
  certbot renew --webroot -w /var/www/certbot --quiet || echo "certbot renew failed" >&2
  sleep 43200 &
  wait "$!"
done
