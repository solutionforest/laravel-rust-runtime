#!/bin/sh
set -eu

until [ -f /data/.migrated ]; do
    sleep 0.5
done

exec php /app/artisan queue:work redis \
    --queue=default \
    --tries=3 \
    --timeout=120 \
    --sleep="${QUEUE_SLEEP:-0}" \
    --no-interaction
