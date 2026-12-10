# syntax=docker/dockerfile:1
#
# WordPress on the Rust supervisor in FastCGI mode:
#   Rust (axum) is the only public HTTP entry -> FastCGI over a private Unix
#   socket -> PHP-FPM -> WordPress index.php.
#
# Pinned WordPress 6.8.3 on PHP 8.3 FPM. The build fails if mysqli (required by
# WordPress) is missing.
ARG WORDPRESS_IMAGE=wordpress:6.8.3-php8.3-fpm

FROM rust:1-bookworm AS rustbuild
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY supervisor/ ./supervisor/
RUN cargo build --release --locked

FROM ${WORDPRESS_IMAGE}
ARG WP_CLI_VERSION=2.12.0

# WordPress requires mysqli (and gd for thumbnails); verify the base image has them.
RUN php -m | grep -qx mysqli \
    && php -m | grep -qx gd

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates procps \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL -o /usr/local/bin/wp \
        "https://github.com/wp-cli/wp-cli/releases/download/v${WP_CLI_VERSION}/wp-cli-${WP_CLI_VERSION}.phar" \
    && chmod +x /usr/local/bin/wp \
    && wp --allow-root --version

COPY --from=rustbuild /src/target/release/laravel-runtime-supervisor /usr/local/bin/supervisor
COPY deploy/wordpress/prepare-wordpress.sh /usr/local/bin/prepare-wordpress.sh
COPY deploy/wordpress/install-seed.sh /usr/local/bin/install-seed.sh
COPY deploy/wordpress/seed.php /usr/local/share/wordpress-seed.php
COPY deploy/wordpress/opcache-bench.ini /usr/local/etc/php/conf.d/zz-opcache-bench.ini

# PHP-FPM listens on a private Unix socket inside the container. Rust connects to
# it; only the Rust HTTP server is published.
RUN sed -i 's#^listen = 127.0.0.1:9000#listen = /data/runtime/php-fpm.sock#' /usr/local/etc/php-fpm.d/www.conf \
    && sed -i 's#^listen = 9000#listen = /data/runtime/php-fpm.sock#' /usr/local/etc/php-fpm.d/zz-docker.conf \
    && printf '\nlisten.owner = www-data\nlisten.group = www-data\nlisten.mode = 0660\npm.max_children = 8\nclear_env = no\n' >> /usr/local/etc/php-fpm.d/www.conf

COPY deploy/wordpress/entrypoint.sh /usr/local/bin/wordpress-entrypoint.sh
RUN chmod +x /usr/local/bin/wordpress-entrypoint.sh /usr/local/bin/prepare-wordpress.sh /usr/local/bin/install-seed.sh

ENV WEB_KIND=fastcgi \
    FASTCGI_DOCROOT=/var/www/html \
    PHP_FPM_BIN=/usr/local/sbin/php-fpm \
    HTTP_LISTEN=0.0.0.0:8080 \
    STATE_DIR=/data

EXPOSE 8080

# Our entrypoint prepares /var/www/html + wp-config.php, then execs the Rust
# supervisor (the upstream entrypoint only does this when CMD is php-fpm).
ENTRYPOINT ["/usr/local/bin/wordpress-entrypoint.sh"]
