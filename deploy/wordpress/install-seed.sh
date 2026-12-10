#!/usr/bin/env bash
# Install WordPress and load the fixed benchmark data set. Run inside the FPM
# container (W-A) or the Rust container (W-B); both have wp-cli and the files.
set -Eeuo pipefail

: "${WP_HOME_URL:?WP_HOME_URL must be set}"

for _ in $(seq 1 120); do
    if wp db check --allow-root >/dev/null 2>&1; then
        break
    fi
    sleep 1
done

if ! wp core is-installed --allow-root >/dev/null 2>&1; then
    wp core install \
        --url="$WP_HOME_URL" \
        --title="WordPress Benchmark" \
        --admin_user=admin \
        --admin_password='AdminPass123!' \
        --admin_email=admin@example.test \
        --skip-email \
        --allow-root
fi

wp option update permalink_structure '/%postname%/' --allow-root >/dev/null
wp rewrite flush --allow-root >/dev/null 2>&1 || true
wp eval-file /usr/local/share/wordpress-seed.php --allow-root

cat > /var/www/html/bench-ping.php <<'PHP'
<?php
header('Content-Type: application/json');
echo '{"ok":true}';
PHP
chown -R www-data:www-data /var/www/html || true
