# A/B benchmark harness

Compares the web runtimes **with the same Laravel application and native queue workers**:

- **A** — Nginx + PHP-FPM (static 8.3.32) + 2 native `queue:work`.
- **B** — Rust supervisor + 8 warm static PHP CLI web workers + 2 native `queue:work`.
- **C** — FrankenPHP (PHP 8.3.37 ZTS) + Laravel Octane (8 workers) + 2 native `queue:work`.

Each stack has its own MySQL, Redis, network and volumes and runs one at a time.

## Run

```bash
# from the repo root; needs Docker Compose v2 + k6 on this host
./bench/run-bench.sh both

# all three stacks, or one stack only (keep it for inspection)
./bench/run-bench.sh all
./bench/run-bench.sh c
KEEP=1 ./bench/run-bench.sh b

# custom arrival rates / ports
CONTROL_RATES=25,100,300 RESIZE_RATES=4,20,60,120 APP_PORT_A=18081 APP_PORT_B=18082 ./bench/run-bench.sh both
```

Outputs:

- `bench/results/summary.md` — generated A/B tables.
- `bench/results/<stack>/run-*.json` — per-rate compact metrics (k6 + server).
- `bench/results/<stack>/env.txt` — host/Docker/PHP/GD and the exact resource limits.
- `bench/results/<stack>/raw/` — raw k6 summaries + logs and the full `resize_jobs` export
  (the large `*.export.json` files are git-ignored).

## What is measured

| Workload | k6 executor | Metrics |
| --- | --- | --- |
| `POST /api/echo` (`k6/control.js`) | constant-arrival-rate | HTTP p50/p95/p99, failures, `dropped_iterations` |
| `POST /api/jobs/resize` (`k6/resize.js`) | constant-arrival-rate | dispatch latency, accepted/rejected, `dropped_iterations` |
| server side | from `resize_jobs` timestamps | queue wait (`started−received`), GD resize time, end-to-end (`finished−received`) p50/p95/p99, done/s, failure rate, backlog at load end, drain time, remaining |

After each resize rate the harness snapshots the backlog, waits for the queue to drain
(`/api/status`), then exports `resize_jobs` since the run start. Percentiles are computed from
server timestamps, not from k6 request duration.

## Fairness notes

- A/B use the **same static-php-cli 8.3.32 common build** (GD 2.1.0, no OPcache); A runs the
  FPM SAPI, B the CLI SAPI. C uses FrankenPHP's own **PHP 8.3.37 ZTS** with OPcache and its
  system-built GD 2.1.0, so its PHP/GD build differs from A/B.
- Web tier: 8 PHP workers each. Queue tier: 2 native `queue:work` each.
- Per-stack caps: web 2.5 CPU / 1.28 GiB, each queue worker 1 CPU / 512 MiB.
- `REDIS_QUEUE_BLOCK_FOR=1` + `--sleep=0` removes the native 1 s poll floor so the web
  runtime's effect on completion time is visible; without it, queue-wait dominates.
- k6 runs on the same host, so the load generator shares the machine with the stacks — a
  connected load-generator host would give cleaner absolute numbers. Stacks never run
  concurrently.

See `bench/results/summary.md` for the latest run and `../README.md` for the interpretation.

## Warm mode comparison (basic vs Octane)

```bash
./bench/run-web-mode.sh      # WEB_MODE=basic then octane, k6 /api/echo 25/100/300
```

It builds the smoke image with Octane dev dependencies (`INSTALL_OCTANE_DEV=true`), runs the
same 8-worker app in `WEB_MODE=basic` and `WEB_MODE=octane`, and writes
`bench/results/web-modes/summary.md` with p95, dropped iterations, CPU and RAM. The production
image is unchanged and still excludes Octane.

## WordPress W-A vs W-B

```bash
./bench/run-wordpress.sh            # W-A (Nginx+FPM), then W-B (Rust+FastCGI+FPM)
./bench/run-wordpress.sh a          # one stack
WP_RATES=10,50,100,200 WP_DURATION=12s ./bench/run-wordpress.sh
```

Both stacks use `wordpress:6.8.3-php8.3-fpm`, identical FPM/OPcache settings, 8 workers, a
2.5 CPU / 1.28 GiB web tier and isolated MySQL 8.4 + volumes. W-B externalises FPM
(`MANAGE_PHP_FPM=false`) so Rust and FPM are measured as separate containers, matching W-A's
nginx/FPM split. The runner installs WordPress and seeds 200 posts, 5 comments each and 20
categories with wp-cli, then runs the six k6 scenarios at 10/50/100/200 rps (admin 5/10/20).
Outputs: `bench/results/wordpress/<stack>/<scenario>/run-*.json`,
`env.txt`, raw k6 logs, and `bench/results/wordpress/summary.md`.

## Large stress (1k–20k offered rps)

```bash
./bench/run-wordpress-stress.sh           # static 1k/5k/10k/20k + php/home/api 100/500/1k/5k
./bench/run-wordpress-stress.sh a         # one stack
WP_STRESS_DURATION=12s ./bench/run-wordpress-stress.sh
```

`bench/wordpress-stress.py` seeds the same data, runs the scenarios, and records achieved rps,
p50/p95/p99, errors, timeouts, dropped iterations, k6 host CPU/RSS, k6 data sent/received and
per-container CPU/RAM. `bench/analyze-wordpress-stress.py` applies the sustainability threshold
(≥99% of offered, p95 ≤200 ms, errors <1%) and identifies the first bottleneck. Note k6 runs on
the same host, so 20k static is load-generator limited (reported explicitly).
