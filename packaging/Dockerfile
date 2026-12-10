# syntax=docker/dockerfile:1

ARG PHP_VERSION=8.3.32

# ---- 1. Laravel application + production Composer vendor -------------------
FROM composer:2 AS appbuild
ARG INSTALL_OCTANE_DEV=false
WORKDIR /app

COPY demo-app/composer.json demo-app/composer.lock ./
# Production builds exclude dev dependencies. The smoke/CI build sets
# INSTALL_OCTANE_DEV=true so the optional Octane mode can be exercised; the
# Cloud/production image never installs it.
RUN if [ "$INSTALL_OCTANE_DEV" = "true" ]; then \
        composer install \
            --no-interaction --no-scripts --no-progress --prefer-dist \
            --optimize-autoloader --ignore-platform-reqs; \
    else \
        composer install \
            --no-dev --no-interaction --no-scripts --no-progress --prefer-dist \
            --optimize-autoloader --ignore-platform-reqs; \
    fi

COPY demo-app/ ./
COPY bridge/ ./bridge/

# The extracted bundle must NOT carry secrets or per-deployment state: the
# external .env is mounted at runtime and storage lives outside the bundle.
RUN rm -f .env database/database.sqlite \
    && rm -rf storage/logs/* \
              storage/framework/cache/data/* \
              storage/framework/sessions/* \
              storage/framework/views/* \
              bootstrap/cache/*.php

# ---- 2. Reproducible app.zip (bundle) + SHA-256 ----------------------------
FROM debian:bookworm-slim AS bundle
RUN apt-get update \
    && apt-get install -y --no-install-recommends zip ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=appbuild /app ./
RUN zip -qr /tmp/app.zip . \
    && sha256sum /tmp/app.zip | awk '{print $1}' > /tmp/app.sha256

# ---- 3. Statically linked PHP CLI from static-php-cli ----------------------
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
    curl -fsSL -o /tmp/php.tar.gz \
        "https://dl.static-php.dev/static-php-cli/common/php-${PHP_VERSION}-cli-linux-${ARCH}.tar.gz"; \
    mkdir -p /php; \
    tar -xzf /tmp/php.tar.gz -C /php; \
    /php/php -v; \
    /php/php -m

# ---- 4. Rust supervisor -----------------------------------------------------
FROM rust:1-bookworm AS rustbuild
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY supervisor/ ./supervisor/
RUN cargo build --release --locked

# ---- 5. Runtime image -------------------------------------------------------
FROM debian:bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        tzdata \
        procps \
    && rm -rf /var/lib/apt/lists/*

COPY --from=phpdl /php/php /opt/php/bin/php
COPY --from=rustbuild /src/target/release/laravel-runtime-supervisor /usr/local/bin/supervisor
COPY --from=bundle /tmp/app.zip /app/dist/app.zip
COPY --from=bundle /tmp/app.sha256 /app/dist/app.sha256
COPY packaging/manifest.json /app/dist/manifest.json

ENV PHP_BIN=/opt/php/bin/php \
    APP_ZIP=/app/dist/app.zip \
    STATE_DIR=/data \
    APP_ENV_FILE=/config/app.env \
    HTTP_LISTEN=0.0.0.0:8080 \
    QUEUE_CONNECTION=redis \
    QUEUE_NAME=default \
    QUEUE_TRIES=3 \
    QUEUE_TIMEOUT=60 \
    QUEUE_SLEEP=1 \
    QUEUE_WORKERS=1 \
    WEB_WORKERS=1 \
    SCHEDULE_ENABLED=true \
    RUN_MIGRATIONS=false \
    EXPECTED_PHP_VERSION=8.3.32

EXPOSE 8080

# /api/status only answers once the warm PHP web worker (and MySQL) are ready,
# so this healthcheck gates the smoke test on a genuinely serving stack.
HEALTHCHECK --interval=5s --timeout=3s --start-period=90s --retries=30 \
    CMD curl -fsS http://127.0.0.1:8080/api/status >/dev/null || exit 1

ENTRYPOINT ["/usr/local/bin/supervisor"]
