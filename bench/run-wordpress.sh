#!/usr/bin/env bash
# W-A (Nginx -> PHP-FPM) vs W-B (Rust -> FastCGI -> PHP-FPM) WordPress benchmark.
# Both stacks use wordpress:6.8.3-php8.3-fpm, identical FPM/OPcache settings, 8
# workers, 2.5 CPU web tier and their own MySQL/volumes. Run one stack at a time.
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

python3 bench/wordpress-bench.py "${STACKS[@]}" \
  --rates "${WP_RATES:-10,50,100,200}" \
  --admin-rates "${WP_ADMIN_RATES:-5,10,20}" \
  --duration "${WP_DURATION:-12s}"

python3 bench/analyze-wordpress.py --results bench/results/wordpress --out bench/results/wordpress/summary.md
echo "[wp-bench] summary: bench/results/wordpress/summary.md"
