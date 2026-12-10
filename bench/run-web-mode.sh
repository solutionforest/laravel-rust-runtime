#!/usr/bin/env bash
# Compare WEB_MODE=basic vs WEB_MODE=octane under the existing k6 HTTP control.
# Octane is installed only in this test build (INSTALL_OCTANE_DEV=true).
set -euo pipefail

cd "$(dirname "$0")/.."

PROJECT=${PROJECT:-web-modes}
PORT=${APP_PORT_WEB_MODE:-18084}
RATES=${CONTROL_RATES:-25,100,300}
DURATION=${CONTROL_DURATION:-15s}

export APP_PORT="$PORT"
export INSTALL_OCTANE_DEV=true
export WEB_WORKERS="${WEB_WORKERS:-8}"
export WEB_MAX_REQUESTS="${WEB_MAX_REQUESTS:-0}"

compose=(docker compose -p "$PROJECT" -f docker-compose.yml)

if ! command -v k6 >/dev/null 2>&1; then
  echo "k6 is required on the load-generator host" >&2
  exit 1
fi

for mode in basic octane; do
  echo "[web-mode] $mode: reset + build + start"
  "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  WEB_MODE="$mode" "${compose[@]}" up -d --build

  python3 bench/web-mode-compare.py \
    --mode "$mode" \
    --base-url "http://127.0.0.1:${PORT}" \
    --out "bench/results/web-modes/${mode}" \
    --rates "$RATES" \
    --duration "$DURATION" \
    --stats-prefix "$PROJECT"
done

"${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
python3 bench/analyze-web-modes.py --results bench/results/web-modes --out bench/results/web-modes/summary.md
