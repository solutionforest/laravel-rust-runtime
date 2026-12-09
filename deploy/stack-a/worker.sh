#!/bin/sh
set -eu

# Same native Laravel queue worker command as stack B; only the container differs.
until [ -f /data/.migrated ]; do
    sleep 0.5
done

exec /opt/php/bin/php /var/www/artisan queue:work redis \
    --queue=default \
    --tries=3 \
    --timeout=120 \
    --sleep=${QUEUE_SLEEP:-1} \
    --no-interaction
