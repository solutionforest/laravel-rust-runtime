#!/usr/bin/env bash
# Reset + build + start the WordPress FastCGI demo, then run the smoke test.
# Usage: ./deploy/wordpress/smoke.sh [--down]
set -euo pipefail

cd "$(dirname "$0")/../.."

export WP_PORT="${WP_PORT:-18090}"
COMPOSE=(docker compose -p wordpress-demo -f deploy/wordpress/compose.yml)

echo "[wordpress] resetting volumes"
"${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true

echo "[wordpress] build + start (Rust FastCGI -> PHP-FPM -> WordPress)"
"${COMPOSE[@]}" up -d --build

set +e
python3 deploy/wordpress/smoke_test.py
STATUS=$?
set -e

if [[ "${1:-}" == "--down" ]]; then
  "${COMPOSE[@]}" down -v --remove-orphans
else
  echo "[wordpress] stack left running at http://127.0.0.1:${WP_PORT} (admin / ${ADMIN_PASS:-AdminPass123!})"
fi

exit "$STATUS"
