#!/usr/bin/env bash
#
# Prepares the WordPress tree the way the official image entrypoint does when
# its CMD is php-fpm, then hands control to the Rust supervisor. We cannot use
# the upstream entrypoint directly because it skips setup when the command is
# not php-fpm/apache.
set -Eeuo pipefail

cd /var/www/html

if [ ! -e index.php ] && [ ! -e wp-includes/version.php ]; then
    echo "wordpress-rust: copying WordPress core into $PWD" >&2

    tar --create --file - --directory /usr/src/wordpress --owner www-data --group www-data . \
        | tar --extract --file -
fi

if [ ! -s wp-config.php ] && [ -s /usr/src/wordpress/wp-config-docker.php ]; then
    echo "wordpress-rust: generating wp-config.php from environment" >&2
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

exec /usr/local/bin/supervisor
