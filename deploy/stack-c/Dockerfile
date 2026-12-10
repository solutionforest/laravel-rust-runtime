# syntax=docker/dockerfile:1
#
# Stack C for the A/B/C comparison: FrankenPHP + Laravel Octane.
# Same Laravel source, samples and queue workers as stacks A and B. FrankenPHP
# uses its own PHP 8.3 (ZTS) build and system GD/libjpeg, so record the version
# and image differences when comparing against the static-php-cli stacks.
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

# Octane is only needed by this stack, so it is added inside the image without
# changing the repository's composer.lock for the other stacks.
RUN composer require 'laravel/octane:^2.6' \
        --no-interaction \
        --no-scripts \
        --no-progress \
        --ignore-platform-reqs \
        --update-with-dependencies \
    && cp vendor/laravel/octane/config/octane.php config/octane.php \
    && rm -f .env database/database.sqlite \
    && rm -rf storage/logs/* \
              storage/framework/cache/data/* \
              storage/framework/sessions/* \
              storage/framework/views/* \
              bootstrap/cache/*.php

FROM dunglas/frankenphp:php8.3

# php-frankenphp-src image ships install-php-extensions; add the extensions the
# demo needs (database, Redis queue, GD/JPEG, process control, sockets).
RUN install-php-extensions \
        pdo_mysql \
        redis \
        gd \
        pcntl \
        sockets \
    && php -m | grep -iE 'gd|pdo_mysql|redis|pcntl|sockets'

WORKDIR /app
COPY --from=appbuild /app /app
COPY deploy/stack-c/entrypoint.sh /usr/local/bin/entrypoint.sh
COPY deploy/stack-c/worker.sh /usr/local/bin/worker.sh
RUN chmod +x /usr/local/bin/entrypoint.sh /usr/local/bin/worker.sh \
    && mkdir -p /app/storage/app/thumbnails

ENV APP_ENV_FILE=/config/app.env \
    APP_STORAGE_PATH=/data/storage \
    OCTANE_WORKERS=8

EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
