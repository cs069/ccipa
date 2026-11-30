#!/bin/sh
# Container start hook (official nginx image runs /docker-entrypoint.d/*.sh before nginx).
set -eu
/etc/ccipa-nginx/render-config.sh
# Pick up renewed certificates: certbot renews in its own container, nginx reloads twice a day.
(
  while :; do
    sleep 43200
    /etc/ccipa-nginx/render-config.sh || true
  done
) &
