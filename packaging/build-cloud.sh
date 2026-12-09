#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ $(uname -s) != Linux || $(uname -m) != x86_64 ]]; then
  echo "The embedded cloud build requires Linux x86_64." >&2
  exit 1
fi

artifacts="$PWD/dist/cloud"
mkdir -p "$artifacts"

download() {
  local url=$1 file=$2 digest=$3
  if ! printf '%s  %s\n' "$digest" "$file" | sha256sum --check --status; then
    curl --fail --silent --show-error --location --retry 3 --output "$file.part" "$url"
    printf '%s  %s\n' "$digest" "$file.part" | sha256sum --check --status
    mv "$file.part" "$file"
  fi
}

download https://dl.static-php.dev/static-php-cli/common/php-8.3.32-cli-linux-x86_64.tar.gz \
  "$artifacts/php.tar.gz" d7ff2bc40846f4efed2757e5929f7469c96f672fbf33eb4bb80cd695534750fe
download https://getcomposer.org/download/2.8.12/composer.phar \
  "$artifacts/composer.phar" f446ea719708bb85fcbf4ef18def5d0515f1f9b4d703f6d820c9c1656e10a2f2
tar -xzf "$artifacts/php.tar.gz" -C "$artifacts" php

export PHP_BIN="$artifacts/php"
export COMPOSER_PHAR="$artifacts/composer.phar"
export PATH="$artifacts:$PATH"
"$PHP_BIN" -r 'foreach (["gd", "pdo_mysql", "pcntl", "sockets", "zip"] as $extension) {
    if (!extension_loaded($extension)) {
        fwrite(STDERR, "Missing PHP extension: $extension\n");
        exit(1);
    }
}'
bash packaging/build-bundle.sh
"$PHP_BIN" "$COMPOSER_PHAR" check-platform-reqs --working-dir=dist/bundle --no-dev

cargo build --locked --release --features embedded
