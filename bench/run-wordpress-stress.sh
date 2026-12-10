#!/usr/bin/env bash
# Large WordPress stress: static HTTP entry at 1k/5k/10k/20k offered rps, plus
# light PHP and real WordPress (home/API). W-A = Nginx+FPM, W-B = Rust+FPM.
set -euo pipefail

cd "$(dirname "$0")/.."

STACKS=("$@")
if [ "${#STACKS[@]}" -eq 0 ]; then
  STACKS=(a b)
fi

if ! command -v k6 >/dev/null 2>&1; then
  echo "k6 is required on the load-generator host" >&2
  exit 1
fi

python3 bench/wordpress-stress.py "${STACKS[@]}" --duration "${WP_STRESS_DURATION:-12s}"
python3 bench/analyze-wordpress-stress.py \
  --results bench/results/wordpress-stress \
  --out bench/results/wordpress-stress/summary.md
echo "[wp-stress] summary: bench/results/wordpress-stress/summary.md"
