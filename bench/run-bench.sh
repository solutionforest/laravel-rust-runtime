#!/usr/bin/env bash
# Build and benchmark one or both stacks in isolation, then write the A/B table.
#
#   ./bench/run-bench.sh            # both stacks (A then B), one at a time
#   ./bench/run-bench.sh a          # stack A only (Nginx + PHP-FPM)
#   ./bench/run-bench.sh b          # stack B only (Rust supervisor + warm PHP)
#   KEEP=1 ./bench/run-bench.sh a   # leave the stack running afterwards
#
# Rates and durations can be overridden:
#   CONTROL_RATES=25,100,300 RESIZE_RATES=4,20,60,120 ./bench/run-bench.sh
set -euo pipefail

cd "$(dirname "$0")/.."

STACKS=${1:-both}
APP_PORT_A=${APP_PORT_A:-18081}
APP_PORT_B=${APP_PORT_B:-18082}
CONTROL_RATES=${CONTROL_RATES:-25,100,300}
RESIZE_RATES=${RESIZE_RATES:-4,20,60,120}
KEEP=${KEEP:-0}
export APP_PORT_A APP_PORT_B

if ! command -v k6 >/dev/null 2>&1; then
  echo "k6 is required on the load-generator host (https://k6.io)" >&2
  exit 1
fi

RESULTS=bench/results

capture_env_a() {
  local compose=(docker compose -p bench-a -f deploy/bench/compose.a.yml)
  mkdir -p "$RESULTS/a"
  {
    echo "== host =="; uname -a; echo
    echo "== docker =="; docker info --format 'CPUs={{.NCPU}} MemTotal={{.MemTotal}}'
    echo "== stack A resource limits =="
    grep -nE "cpus:|mem_limit:|pm.max_children|name:" deploy/bench/compose.a.yml deploy/stack-a/www.conf
    echo "== php (CLI, used by queue workers) =="
    "${compose[@]}" exec -T fpm-a /opt/php/bin/php -v
    "${compose[@]}" exec -T fpm-a /opt/php/bin/php -r 'echo "GD=".gd_info()["GD Version"]."\n";'
    echo "== php modules =="
    "${compose[@]}" exec -T fpm-a /opt/php/bin/php -m
    echo "== php-fpm =="
    "${compose[@]}" exec -T fpm-a /opt/php/sbin/php-fpm -i 2>/dev/null | grep -iE "PHP Version|GD Version|libJPEG|FreeType Version" || true
  } > "$RESULTS/a/env.txt" 2>&1
}

capture_env_b() {
  local compose=(docker compose -p bench-b -f deploy/bench/compose.b.yml)
  mkdir -p "$RESULTS/b"
  {
    echo "== host =="; uname -a; echo
    echo "== docker =="; docker info --format 'CPUs={{.NCPU}} MemTotal={{.MemTotal}}'
    echo "== stack B resource limits / workers =="
    grep -nE "cpus:|mem_limit:|WEB_WORKERS|QUEUE_WORKERS|queue-b|name:" deploy/bench/compose.b.yml
    echo "== php (static CLI used for web + queue) =="
    "${compose[@]}" exec -T app /opt/php/bin/php -v
    "${compose[@]}" exec -T app /opt/php/bin/php -r 'echo "GD=".gd_info()["GD Version"]."\n";'
    echo "== php modules =="
    "${compose[@]}" exec -T app /opt/php/bin/php -m
  } > "$RESULTS/b/env.txt" 2>&1
}

run_a() {
  local compose=(docker compose -p bench-a -f deploy/bench/compose.a.yml)
  echo "[bench] stack A: reset + build + start (2 queue workers)"
  "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  "${compose[@]}" up -d --build --scale worker-a=2
  capture_env_a
  echo "[bench] stack A: k6 control=$CONTROL_RATES resize=$RESIZE_RATES"
  python3 bench/harness.py \
    --stack a --base-url "http://127.0.0.1:${APP_PORT_A}" --out "$RESULTS/a" \
    --control-rates "$CONTROL_RATES" --resize-rates "$RESIZE_RATES" \
    --stats-prefix bench-a
  if [ "$KEEP" != "1" ]; then
    "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  fi
}

run_b() {
  local compose=(docker compose -p bench-b -f deploy/bench/compose.b.yml)
  echo "[bench] stack B: reset + build + start (8 web workers, 2 separate queue workers)"
  "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  "${compose[@]}" up -d --build --scale queue-b=2
  capture_env_b
  echo "[bench] stack B: k6 control=$CONTROL_RATES resize=$RESIZE_RATES"
  python3 bench/harness.py \
    --stack b --base-url "http://127.0.0.1:${APP_PORT_B}" --out "$RESULTS/b" \
    --control-rates "$CONTROL_RATES" --resize-rates "$RESIZE_RATES" \
    --stats-prefix bench-b
  if [ "$KEEP" != "1" ]; then
    "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  fi
}

case "$STACKS" in
  a) run_a ;;
  b) run_b ;;
  both) run_a; run_b ;;
  *) echo "usage: $0 [a|b|both]" >&2; exit 1 ;;
esac

python3 bench/analyze.py --results "$RESULTS" --out "$RESULTS/summary.md"
echo "[bench] done. A/B table: $RESULTS/summary.md"
