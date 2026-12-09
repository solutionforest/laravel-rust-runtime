# syntax=docker/dockerfile:1
#
# Stack A for the A/B benchmark: Nginx + PHP-FPM serving the same Laravel source
# as the Rust supervisor stack. PHP-FPM comes from the *same* static-php-cli
# 8.3.32 "common" build as stack B's CLI PHP, so the PHP version, extensions and
# bundled GD/libjpeg are identical; only the SAPI differs (FPM vs CLI).
ARG PHP_VERSION=8.3.32

FROM composer:2 AS appbuild
WORKDIR /app
COPY demo-app/composer.json demo-app/composer.lock ./
RUN composer install \
        --no-dev \
        --no-interaction \
        --no-scripts \
        --no-progress \
        --prefer-dist \
        --optimize-autoloader \
        --ignore-platform-reqs
COPY demo-app/ ./
COPY bridge/ ./bridge/
RUN rm -f .env database/database.sqlite \
    && rm -rf storage/logs/* \
              storage/framework/cache/data/* \
              storage/framework/sessions/* \
              storage/framework/views/* \
              bootstrap/cache/*.php

FROM debian:bookworm-slim AS phpdl
ARG PHP_VERSION
ARG TARGETARCH
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN set -eux; \
    case "$TARGETARCH" in \
        amd64) ARCH=x86_64 ;; \
        arm64) ARCH=aarch64 ;; \
        *) echo "unsupported TARGETARCH=$TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /tmp/cli.tar.gz "https://dl.static-php.dev/static-php-cli/common/php-${PHP_VERSION}-cli-linux-${ARCH}.tar.gz"; \
    curl -fsSL -o /tmp/fpm.tar.gz "https://dl.static-php.dev/static-php-cli/common/php-${PHP_VERSION}-fpm-linux-${ARCH}.tar.gz"; \
    mkdir -p /opt/php/bin /opt/php/sbin; \
    tar -xzf /tmp/cli.tar.gz -C /opt/php/bin; \
    tar -xzf /tmp/fpm.tar.gz -C /opt/php/sbin; \
    chmod +x /opt/php/bin/php /opt/php/sbin/php-fpm; \
    /opt/php/bin/php -v; \
    /opt/php/sbin/php-fpm -v

# ---- PHP-FPM runtime (also used for the native queue workers) --------------
FROM debian:bookworm-slim AS php-fpm
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*
COPY --from=phpdl /opt/php/bin/php /opt/php/bin/php
COPY --from=phpdl /opt/php/sbin/php-fpm /opt/php/sbin/php-fpm
COPY deploy/stack-a/php-fpm.conf /etc/php-fpm.conf
COPY deploy/stack-a/www.conf /etc/php-fpm.d/www.conf
COPY deploy/stack-a/entrypoint.sh /usr/local/bin/entrypoint.sh
COPY deploy/stack-a/worker.sh /usr/local/bin/worker.sh
RUN chmod +x /usr/local/bin/entrypoint.sh /usr/local/bin/worker.sh

WORKDIR /var/www
COPY --from=appbuild /app /var/www
RUN mkdir -p /var/www/storage/app/thumbnails

ENV APP_ENV_FILE=/config/app.env \
    APP_STORAGE_PATH=/data/storage
EXPOSE 9000
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]

# ---- Nginx runtime (static assets + FastCGI proxy) -------------------------
FROM nginx:1.27-alpine AS nginx
COPY deploy/stack-a/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=appbuild /app/public /var/www/public
EXPOSE 80
