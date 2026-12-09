#!/usr/bin/env bash
# Build a reproducible app.zip from demo-app/ + bridge/ for use with a native
# (non-Docker) supervisor run. Requires php, composer and zip on PATH.
#
# The Docker image builds the same bundle internally; this script is for local
# inspection or running the supervisor directly on a Linux host.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
BUILD="$ROOT/dist/bundle"
OUT="$ROOT/dist"

rm -rf "$BUILD"
mkdir -p "$BUILD" "$OUT"

(
  cd "$ROOT/demo-app"
  tar -cf - \
    --exclude vendor \
    --exclude .env \
    --exclude database/database.sqlite \
    --exclude 'storage/logs/*' \
    --exclude 'storage/framework/cache/data/*' \
    --exclude 'storage/framework/sessions/*' \
    --exclude 'storage/framework/views/*' \
    .
) | (cd "$BUILD" && tar -xf -)

cp -R "$ROOT/bridge" "$BUILD/bridge"

(
  cd "$BUILD"
  composer install \
    --no-dev \
    --no-interaction \
    --no-scripts \
    --prefer-dist \
    --optimize-autoloader \
    --ignore-platform-reqs
  zip -qr "$OUT/app.zip" .
)

SHA=$(sha256sum "$OUT/app.zip" 2>/dev/null | awk '{print $1}' || shasum -a 256 "$OUT/app.zip" | awk '{print $1}')
echo "$SHA" > "$OUT/app.sha256"
cp "$ROOT/packaging/manifest.json" "$OUT/manifest.json"

echo "built $OUT/app.zip"
echo "sha256 $SHA"
