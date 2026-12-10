# syntax=docker/dockerfile:1
#
# W-A (control): Nginx -> PHP-FPM, using the same WordPress/PHP-FPM base image and
# the same OPcache/FPM settings as W-B. Nginx and FPM are separate services in
# Compose so web and FPM CPU/RAM can be measured independently.
ARG WORDPRESS_IMAGE=wordpress:6.8.3-php8.3-fpm
FROM ${WORDPRESS_IMAGE}
ARG WP_CLI_VERSION=2.12.0

RUN php -m | grep -qx mysqli \
    && php -m | grep -qx gd

RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx procps curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL -o /usr/local/bin/wp \
        "https://github.com/wp-cli/wp-cli/releases/download/v${WP_CLI_VERSION}/wp-cli-${WP_CLI_VERSION}.phar" \
    && chmod +x /usr/local/bin/wp \
    && wp --allow-root --version

COPY deploy/wordpress/prepare-wordpress.sh /usr/local/bin/prepare-wordpress.sh
COPY deploy/wordpress/install-seed.sh /usr/local/bin/install-seed.sh
COPY deploy/wordpress/seed.php /usr/local/share/wordpress-seed.php
COPY deploy/wordpress/opcache-bench.ini /usr/local/etc/php/conf.d/zz-opcache-bench.ini
COPY deploy/wordpress-a/fpm-entrypoint.sh /usr/local/bin/fpm-entrypoint.sh
COPY deploy/wordpress-a/nginx.conf /etc/nginx/conf.d/default.conf

RUN rm -f /etc/nginx/sites-enabled/default \
    && sed -i 's#^listen = 127.0.0.1:9000#listen = /data/runtime/php-fpm.sock#' /usr/local/etc/php-fpm.d/www.conf \
    && sed -i 's#^listen = 9000#listen = /data/runtime/php-fpm.sock#' /usr/local/etc/php-fpm.d/zz-docker.conf \
    && printf '\nlisten.owner = www-data\nlisten.group = www-data\nlisten.mode = 0660\npm.max_children = 8\nclear_env = no\n' >> /usr/local/etc/php-fpm.d/www.conf \
    && chmod +x /usr/local/bin/prepare-wordpress.sh /usr/local/bin/install-seed.sh /usr/local/bin/fpm-entrypoint.sh

EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/fpm-entrypoint.sh"]
