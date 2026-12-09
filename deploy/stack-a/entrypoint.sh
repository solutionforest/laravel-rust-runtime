#!/bin/sh
set -eu

mkdir -p \
    /data/storage/app/thumbnails \
    /data/storage/framework/cache/data \
    /data/storage/framework/sessions \
    /data/storage/framework/views \
    /data/storage/logs

attempts=0
until /opt/php/bin/php /var/www/artisan migrate --force --no-interaction; do
    attempts=$((attempts + 1))
    if [ "$attempts" -ge 120 ]; then
        echo "migrations failed after ${attempts} attempts" >&2
        exit 1
    fi
    echo "waiting for database (attempt ${attempts})..." >&2
    sleep 1
done

touch /data/.migrated
echo "stack-a: migrations complete, starting php-fpm" >&2

exec /opt/php/sbin/php-fpm -F -R -y /etc/php-fpm.conf
