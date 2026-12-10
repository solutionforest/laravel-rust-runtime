#!/usr/bin/env bash
set -Eeuo pipefail

/usr/local/bin/prepare-wordpress.sh

exec /usr/local/sbin/php-fpm -F
