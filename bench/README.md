# A/B benchmark harness

Compares the two web runtimes **with the same Laravel application and native queue workers**:

- **A** — Nginx + PHP-FPM (static 8.3.32) + 2 native `queue:work`.
- **B** — Rust supervisor + 8 warm static PHP CLI web workers + 2 native `queue:work`.

Each stack has its own MySQL, Redis, network and volumes and runs one at a time.

## Run

```bash
# from the repo root; needs Docker Compose v2 + k6 on this host
./bench/run-bench.sh both

# one stack only / keep it running for inspection
./bench/run-bench.sh a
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

- Both stacks use the **same static-php-cli 8.3.32 common build** (GD 2.1.0, libjpeg 6b);
  A runs the FPM SAPI, B the CLI SAPI.
- Web tier: 8 PHP workers each. Queue tier: 2 native `queue:work` each.
- Per-stack caps: web 2.5 CPU, each queue worker 1 CPU / 512 MiB, ~2.25 GiB total.
- `REDIS_QUEUE_BLOCK_FOR=1` + `--sleep=0` removes the native 1 s poll floor so the web
  runtime's effect on completion time is visible; without it, queue-wait dominates.
- k6 runs on the same host, so the load generator shares the machine with the stacks — a
  connected load-generator host would give cleaner absolute numbers. Stacks never run
  concurrently.

See `bench/results/summary.md` for the latest run and `../README.md` for the interpretation.
