#!/usr/bin/env bash
# Single command to run the demo: web + queue + schedule from one Laravel bundle.
set -euo pipefail
cd "$(dirname "$0")"
exec docker compose up --build "$@"
