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

# WordPress requires mysqli (and gd for thumbnails); verify the base image has them.
RUN php -m | grep -qx mysqli \
    && php -m | grep -qx gd

COPY --from=rustbuild /src/target/release/laravel-runtime-supervisor /usr/local/bin/supervisor

# PHP-FPM listens on a private Unix socket inside the container. Rust connects to
# it; only the Rust HTTP server is published.
RUN sed -i 's#^listen = 127.0.0.1:9000#listen = /data/runtime/php-fpm.sock#' /usr/local/etc/php-fpm.d/www.conf \
    && sed -i 's#^listen = 9000#listen = /data/runtime/php-fpm.sock#' /usr/local/etc/php-fpm.d/zz-docker.conf \
    && printf '\nlisten.owner = www-data\nlisten.group = www-data\nlisten.mode = 0660\npm.max_children = 8\nclear_env = no\n' >> /usr/local/etc/php-fpm.d/www.conf

COPY deploy/wordpress/entrypoint.sh /usr/local/bin/wordpress-entrypoint.sh
RUN chmod +x /usr/local/bin/wordpress-entrypoint.sh

ENV WEB_KIND=fastcgi \
    FASTCGI_DOCROOT=/var/www/html \
    PHP_FPM_BIN=/usr/local/sbin/php-fpm \
    HTTP_LISTEN=0.0.0.0:8080 \
    STATE_DIR=/data

EXPOSE 8080

# Our entrypoint prepares /var/www/html + wp-config.php, then execs the Rust
# supervisor (the upstream entrypoint only does this when CMD is php-fpm).
ENTRYPOINT ["/usr/local/bin/wordpress-entrypoint.sh"]
