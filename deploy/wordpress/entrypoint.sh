#!/usr/bin/env bash
#
# Prepares the WordPress tree, then hands control to the Rust supervisor.
# The upstream WordPress entrypoint only runs its setup when CMD is php-fpm,
# so we use the shared prepare script instead.
set -Eeuo pipefail

/usr/local/bin/prepare-wordpress.sh

exec /usr/local/bin/supervisor
