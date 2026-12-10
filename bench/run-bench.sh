#!/usr/bin/env bash
# Build and benchmark the web-runtime stacks in isolation, then write the table.
#
#   ./bench/run-bench.sh all        # A (Nginx+FPM), B (Rust+warm PHP), C (FrankenPHP+Octane)
#   ./bench/run-bench.sh both       # A + B (the original image-resize comparison)
#   ./bench/run-bench.sh c          # stack C only
#   ./bench/run-bench.sh a b c      # any combination, run one at a time
#
# Rates and durations can be overridden:
#   CONTROL_RATES=25,100,300 RESIZE_RATES=4,20,60,120 ./bench/run-bench.sh all
set -euo pipefail

cd "$(dirname "$0")/.."

if [ "$#" -eq 0 ]; then
  set -- both
fi
if [ "$1" = "all" ]; then
  set -- a b c
elif [ "$1" = "both" ]; then
  set -- a b
fi

APP_PORT_A=${APP_PORT_A:-18081}
APP_PORT_B=${APP_PORT_B:-18082}
APP_PORT_C=${APP_PORT_C:-18083}
CONTROL_RATES=${CONTROL_RATES:-25,100,300}
RESIZE_RATES=${RESIZE_RATES:-4,20,60,120}
KEEP=${KEEP:-0}
export APP_PORT_A APP_PORT_B APP_PORT_C

if ! command -v k6 >/dev/null 2>&1; then
  echo "k6 is required on the load-generator host (https://k6.io)" >&2
  exit 1
fi

RESULTS=bench/results
mkdir -p "$RESULTS"

capture_common() {
  echo "== host =="; uname -a; echo
  echo "== docker =="; docker info --format 'CPUs={{.NCPU}} MemTotal={{.MemTotal}}'
}

capture_env_a() {
  local compose=(docker compose -p bench-a -f deploy/bench/compose.a.yml)
  mkdir -p "$RESULTS/a"
  {
    capture_common
    echo "== stack A resource limits =="
    grep -nE "cpus:|mem_limit:|pm.max_children|name:" deploy/bench/compose.a.yml deploy/stack-a/www.conf
    echo "== php (static CLI, used by queue workers) =="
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
    capture_common
    echo "== stack B resource limits / workers =="
    grep -nE "cpus:|mem_limit:|WEB_WORKERS|QUEUE_WORKERS|queue-b|name:" deploy/bench/compose.b.yml
    echo "== php (static CLI used for web + queue) =="
    "${compose[@]}" exec -T app /opt/php/bin/php -v
    "${compose[@]}" exec -T app /opt/php/bin/php -r 'echo "GD=".gd_info()["GD Version"]."\n";'
    echo "== php modules =="
    "${compose[@]}" exec -T app /opt/php/bin/php -m
  } > "$RESULTS/b/env.txt" 2>&1
}

capture_env_c() {
  local compose=(docker compose -p bench-c -f deploy/bench/compose.c.yml)
  mkdir -p "$RESULTS/c"
  {
    capture_common
    echo "== stack C resource limits / workers =="
    grep -nE "cpus:|mem_limit:|OCTANE_WORKERS|QUEUE_SLEEP|queue-c|name:" deploy/bench/compose.c.yml
    echo "== php =="
    "${compose[@]}" exec -T frankenphp-c php -v
    "${compose[@]}" exec -T frankenphp-c php -r 'echo "GD=".gd_info()["GD Version"]."\n";'
    echo "== frankenphp =="
    "${compose[@]}" exec -T frankenphp-c frankenphp version
    echo "== octane package =="
    "${compose[@]}" exec -T frankenphp-c sh -c 'grep -A1 "\"laravel/octane\"" /app/composer.json || true'
    echo "== php modules =="
    "${compose[@]}" exec -T frankenphp-c php -m
    echo "== gd details =="
    "${compose[@]}" exec -T frankenphp-c php -r 'print_r(gd_info());'
  } > "$RESULTS/c/env.txt" 2>&1
}

run_a() {
  local compose=(docker compose -p bench-a -f deploy/bench/compose.a.yml)
  echo "[bench] stack A: reset + build + start (Nginx + PHP-FPM, 2 queue workers)"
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
  echo "[bench] stack B: reset + build + start (Rust bridge, 8 warm web, 2 queue)"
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

run_c() {
  local compose=(docker compose -p bench-c -f deploy/bench/compose.c.yml)
  echo "[bench] stack C: reset + build + start (FrankenPHP + Octane, 2 queue)"
  "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  "${compose[@]}" up -d --build --scale queue-c=2
  capture_env_c
  echo "[bench] stack C: k6 control=$CONTROL_RATES resize=$RESIZE_RATES"
  python3 bench/harness.py \
    --stack c --base-url "http://127.0.0.1:${APP_PORT_C}" --out "$RESULTS/c" \
    --control-rates "$CONTROL_RATES" --resize-rates "$RESIZE_RATES" \
    --stats-prefix bench-c
  if [ "$KEEP" != "1" ]; then
    "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  fi
}

for stack in "$@"; do
  case "$stack" in
    a) run_a ;;
    b) run_b ;;
    c) run_c ;;
    *) echo "usage: $0 [all|both|a|b|c] [...]" >&2; exit 1 ;;
  esac
done

python3 bench/analyze.py --results "$RESULTS" --out "$RESULTS/summary.md"
echo "[bench] done. comparison table: $RESULTS/summary.md"
