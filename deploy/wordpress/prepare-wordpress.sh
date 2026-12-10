#!/usr/bin/env bash
#
# Shared WordPress preparation used by both benchmark stacks:
#  - W-A (Nginx -> PHP-FPM)
#  - W-B (Rust -> FastCGI -> PHP-FPM)
# Copies the core into the mounted docroot and generates wp-config.php from the
# WORDPRESS_* environment, matching the official image behaviour.
set -Eeuo pipefail

cd /var/www/html

if [ ! -e index.php ] && [ ! -e wp-includes/version.php ]; then
    echo "wordpress: copying core into $PWD" >&2
    tar --create --file - --directory /usr/src/wordpress --owner www-data --group www-data . \
        | tar --extract --file -
fi

if [ ! -s wp-config.php ] && [ -s /usr/src/wordpress/wp-config-docker.php ]; then
    echo "wordpress: generating wp-config.php from environment" >&2
    awk '
        /put your unique phrase here/ {
            cmd = "head -c1m /dev/urandom | sha1sum | cut -d\\  -f1"
            cmd | getline str
            close(cmd)
            gsub("put your unique phrase here", str)
        }
        { print }
    ' /usr/src/wordpress/wp-config-docker.php > wp-config.php
fi

chown -R www-data:www-data /var/www/html || true
