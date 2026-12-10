#!/bin/sh
set -eu

mkdir -p \
    /data/storage/app/thumbnails \
    /data/storage/framework/cache/data \
    /data/storage/framework/sessions \
    /data/storage/framework/views \
    /data/storage/logs

attempts=0
until php /app/artisan migrate --force --no-interaction; do
    attempts=$((attempts + 1))
    if [ "$attempts" -ge 120 ]; then
        echo "migrations failed after ${attempts} attempts" >&2
        exit 1
    fi
    echo "waiting for database (attempt ${attempts})..." >&2
    sleep 1
done

touch /data/.migrated
echo "stack-c: migrations complete, starting FrankenPHP + Octane" >&2

exec php /app/artisan octane:start \
    --server=frankenphp \
    --host=0.0.0.0 \
    --port=8080 \
    --workers="${OCTANE_WORKERS:-8}" \
    --max-requests=0
