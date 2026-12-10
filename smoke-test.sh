#!/usr/bin/env bash
# One-command acceptance run: reset demo state, build + start the stack, then
# execute the end-to-end smoke test. Leaves the stack running so you can open
# http://localhost:8080 afterwards. Pass --down to tear it down at the end.
set -euo pipefail

cd "$(dirname "$0")"

TEARDOWN=0
if [[ "${1:-}" == "--down" ]]; then
  TEARDOWN=1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required to run the smoke test" >&2
  exit 1
fi

# Test routes are only registered outside production, so drive the smoke stack
# with a copy of demo.env that sets APP_ENV=local.
SMOKE_ENV_FILE="./.smoke.env"
sed 's/^APP_ENV=.*/APP_ENV=local/' demo.env > "$SMOKE_ENV_FILE"
export SMOKE_ENV_FILE
# Keep one warm worker for the isolation checks, and do not recycle it mid-test.
export WEB_WORKERS=1
export WEB_MAX_REQUESTS=0

MODES="${SMOKE_WEB_MODES:-basic}"
case ",$MODES," in
  *,octane,*) export INSTALL_OCTANE_DEV=true ;;
  *) export INSTALL_OCTANE_DEV=false ;;
esac

export BASE="${BASE:-http://127.0.0.1:${APP_PORT:-8080}}"
STATUS=0

for mode in $(echo "$MODES" | tr ',' ' '); do
  echo "[smoke] mode=$mode: resetting volumes for a deterministic first-boot extraction"
  docker compose down -v --remove-orphans >/dev/null 2>&1 || true

  echo "[smoke] mode=$mode: build + start (INSTALL_OCTANE_DEV=$INSTALL_OCTANE_DEV)"
  WEB_MODE="$mode" docker compose up -d --build
  export WEB_MODE="$mode"

  echo "[smoke] mode=$mode: running assertions"
  set +e
  python3 smoke_test.py
  mode_status=$?
  set -e

  if [ "$mode_status" -ne 0 ]; then
    STATUS="$mode_status"
    break
  fi
done

if [[ "$TEARDOWN" == "1" ]]; then
  echo "[smoke] tearing down"
  docker compose down -v --remove-orphans
else
  echo "[smoke] stack left running at http://localhost:${APP_PORT:-8080} (docker compose logs -f app)"
fi

exit "$STATUS"
