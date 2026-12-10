# Laravel + Rust supervisor PoC — Web + Queue + Schedule from one ZIP

A Linux proof of concept for a “drop and run” Laravel runtime:

- **One command** (`docker compose up --build`) starts **Web + Queue + Schedule**.
- All three use **one Laravel bundle** (`app.zip`, including `vendor/` and front-end assets)
  and **one external `.env`**.
- **Web** is an HTTP request received by the Rust supervisor, forwarded over a Unix-domain
  socket to a **warm PHP worker** that calls the Laravel HTTP kernel directly.
- **Queue** is the native, persistent `php artisan queue:work redis` process managed by Rust.
- **Schedule** is the native `php artisan schedule:run` invoked by a Rust wall-clock minute
  ticker — no Linux cron.

The Laravel application itself is untouched: it still uses `dispatch()`, ordinary Job
classes, retries, `failed_jobs`, and ordinary `Schedule` definitions.

## Measured performance

These k6 results compare Nginx + PHP-FPM with the Rust HTTP bridge and warm PHP.
Both stacks used eight web workers, two native Laravel Redis queue workers, PHP
8.3.32, and the same Laravel application and image fixtures. The load generator
and Linux arm64 Compose stacks shared one Apple Silicon host.

| Workload | Nginx + PHP-FPM | Rust + warm PHP |
| --- | ---: | ---: |
| HTTP echo at 25 requests/s, p95 | 50.8 ms | 4.6 ms |
| Resize at 20 jobs/s offered, completed jobs/s | 19.32 | 20.03 |
| Resize at 20 jobs/s offered, server-side completion p95 | 37.0 ms | 35.0 ms |
| Resize at 60 jobs/s offered, completed jobs/s | 34.79 | 58.69 |
| Resize at 120 jobs/s offered, completed jobs/s | 34.24 | 73.07 |

At 120 resize jobs/s offered, k6 dropped 1,227 iterations against PHP-FPM and
zero against Rust. Rust's queue ended the load window with 989 jobs pending and
drained them in 12.27 s. Median resize compute time was 16 ms for both stacks at
this load. Faster request acceptance increased completion throughput and exposed
a queue bottleneck. Use the dropped iterations and backlog alongside completion
latency when reading the [full results](bench/results/summary.md).

## Recorded target

| Item | Value |
| --- | --- |
| Target OS / arch | Linux; built and tested on **linux/arm64 (aarch64)** via Docker |
| Same Dockerfile for | **linux/amd64 (x86_64)** — `TARGETARCH` selects the static PHP artifact |
| PHP | **8.3.32**, NTS, statically linked (static-php-cli “common” prebuilt) |
| Laravel | **12.76.0** |
| Queue driver | Redis (phpredis), `queue:work redis --queue=default --tries=3 --timeout=60` |
| Database | MySQL 8.4 (Docker Compose) |
| Packaging | Engine + external bundle: Rust supervisor + static PHP + `app.zip` |

Static PHP extensions present in the chosen build (verified with `php -m`):
`bcmath, curl, dom, fileinfo, gd, mbstring, mysqlnd, openssl, pcntl, pdo, pdo_mysql,
phar, posix, redis, session, sockets, tokenizer, xml, zip, zlib`.

Measured build sizes: `app.zip` **8.48 MiB**, final image **204 MB** (Debian + PHP +
Rust binary + bundle).

## Quick start (single command)

Prerequisites: Docker with Compose v2 (tested: Docker 29.8.2 on Apple Silicon, Linux
containers). First build downloads Composer packages, Rust crates and the static PHP
binary, so it needs network access.

```bash
cd laravel-rust-poc
docker compose up --build
# or: ./run.sh
# port 8080 busy? APP_PORT=18080 docker compose up --build
```

Then open <http://localhost:8080>.

What happens on boot (see `docker compose logs -f app`):

1. Rust hashes `app.zip` (SHA-256), extracts it once to `/data/releases/<digest>/`, and
   reuses that directory on restart.
2. Rust runs `artisan migrate --force` (retrying until MySQL is ready).
3. Rust starts the warm PHP **web** worker, the native **queue** worker, and the
   **schedule** ticker.
4. Rust serves HTTP on `:8080`; `/api/status` only answers once the PHP web worker and
   database are ready.

## Demo

The dashboard has buttons for each path; the same behaviour is available over HTTP:

| Request | Behaviour |
| --- | --- |
| `GET /` | HTML dashboard, rendered by Laravel through Rust → PHP IPC |
| `GET /assets/demo.css` | Packaged front-end asset, served directly from the extracted ZIP |
| `POST /api/echo` | Echoes method, path, selected headers and JSON body (proves the bridge) |
| `GET /api/status` | JSON: queue pending, job-event counts, `failed_jobs`, heartbeat |
| `POST /api/jobs/basic` | Dispatches `RecordJob`; the queue worker writes a DB row |
| `POST /api/jobs/retry` | Dispatches `FlakyJob`; fails twice then succeeds on attempt 3 |
| `POST /api/jobs/fail` | Dispatches `FailingJob`; lands in `failed_jobs` |
| `POST /api/jobs/long` | Dispatches an 8s `LongJob`; web stays responsive meanwhile |
| `POST /api/jobs/resize` | Creates a `resize_jobs` row and dispatches `ResizeImageJob`; returns **202 + job id** |
| `GET /api/jobs/{id}` | Resize job status/progress/result (queue wait, resize ms, dimensions, thumbnail) |
| `GET /api/jobs/{id}/thumbnail` | The generated JPEG thumbnail |
| `GET /api/resize/samples` | Fixed sample JPEG list |
| `GET /api/resize/export?since=...` | All resize rows with server timestamps (used by the benchmark) |

The scheduled task (`demo:heartbeat`, `->everyMinute()->withoutOverlapping()`) updates the
`heartbeats` table. Rust fires a native `schedule:run` at boot and every wall-clock minute.

Try it:

```bash
curl -s localhost:8080/api/status | python3 -m json.tool
curl -s -X POST localhost:8080/api/jobs/basic -H 'content-type: application/json' -d '{"label":"manual"}'
curl -s -X POST localhost:8080/api/jobs/retry -H 'content-type: application/json' -d '{}'
curl -s -X POST localhost:8080/api/jobs/fail  -H 'content-type: application/json' -d '{}'
curl -s -X POST localhost:8080/api/jobs/long  -H 'content-type: application/json' -d '{"seconds":8}'
```

## Automated acceptance test

```bash
./smoke-test.sh          # resets volumes, builds, starts, runs assertions, leaves stack up
./smoke-test.sh --down   # same, then tears the stack down
```

`smoke_test.py` covers 58 assertions: HTML/asset/JSON echo through the Rust→PHP bridge,
basic job, retry-then-succeed, `failed_jobs`, long-job non-blocking web, image resize
(202 + job id, terminal status for every accepted job, download + real JPEG format +
dimensions + aspect ratio), scheduled heartbeat increments, queue-worker respawn after
`SIGKILL`, and bundle reuse after an app restart.

Result from this workspace (final image): **58/58 checks passed**.

```
PASS  web: dashboard HTML body through PHP
PASS  web: JSON body preserved through IPC
PASS  queue: basic job processed and written to DB
PASS  queue: retry job succeeded on attempt 3  [3]
PASS  queue: failing job written to failed_jobs
PASS  concurrency: web served during long job  [0.005s]
PASS  schedule: minute ticker increments heartbeat  [2 -> 3]
PASS  resilience: queue worker respawned after SIGKILL  [24 -> [150]]
PASS  restart: cached bundle reused (no re-extraction)  [True]
==== 58/58 checks passed ====
```

Representative supervisor log:

```
[supervisor] extracted release 70cd801ee15a to /data/releases/70cd8... (6338 files)
[supervisor] release ready: digest=70cd801ee15a reused=false
[supervisor] migrations completed
[supervisor] web: started pid 23
[supervisor] queue: started pid 24
[supervisor] web: PHP web worker connected over unix socket
[supervisor] schedule: tick completed
[supervisor] queue: exited with signal: 9 (SIGKILL), restarting
[supervisor] queue: started pid 150
[supervisor] reusing cached release 70cd801ee15a ... (skipped extraction)
[supervisor] release ready: digest=70cd801ee15a reused=true
```

## How it works

```
        HTTP :8080                                Redis
 client ───► Rust supervisor (axum) ──► unix ──► warm PHP web worker (Laravel HTTP kernel)
                    │  length-prefixed JSON IPC              │ dispatch()
                    │                                        ▼
                    ├── php artisan queue:work redis ◄──── Redis queue ──► DB / failed_jobs
                    └── every minute: php artisan schedule:run ──► DB (heartbeats)
```

### Rust supervisor (`supervisor/`)

- Reads config from environment (`APP_ZIP`, `PHP_BIN`, `STATE_DIR`, `APP_ENV_FILE`,
  `HTTP_LISTEN`, queue options).
- `release.rs`: SHA-256 content-addressed extraction with path-traversal protection,
  required-entry validation, staging + atomic rename, and `.complete` marker for reuse.
- `web.rs`: axum HTTP server. `/healthz` is answered by Rust; `/assets/*` is served
  straight from the extracted `public/`; everything else is forwarded to the PHP worker.
- `ipc.rs`: 4-byte big-endian length + UTF-8 JSON; bodies are base64 so binary data
  survives. Frames are capped at 32 MiB.
- `supervise.rs`: spawns each long-lived child and restarts it with bounded exponential
  backoff; runs migrations before workers; installs SIGTERM/SIGINT handling that forwards
  to children (SIGTERM, then SIGKILL after a grace period).

### PHP web worker (`bridge/web-worker.php`)

Boots Laravel once (`vendor/autoload.php` + `bootstrap/app.php` + `Kernel::bootstrap()`),
then loops over the Unix socket. Each frame becomes a Symfony/Laravel `Request`, handled by
`Illuminate\Contracts\Http\Kernel::handle()`, and the status/headers/body are framed back.
Scoped instances are forgotten after each request and the process stays warm.

### Bundle, external env, writable storage

`bootstrap/app.php` in the demo honours two supervisor-provided variables:

- `APP_ENV_FILE` → `useEnvironmentPath()` / `loadEnvironmentFrom()`, so the **external**
  `.env` is used even though the extracted code bundle has no `.env`.
- `APP_STORAGE_PATH` → `useStoragePath()`, so logs/cache/sessions/views live in the
  separate writable `/data/storage` volume, outside the extracted bundle.

### Native queue and schedule semantics

Queue and schedule are not reimplemented: Rust supervises the native Laravel processes.
That preserves `dispatch()`, Job serialization, middleware, retries/backoff, `failed_jobs`,
queue events, and the full `Schedule` definition. The Rust minute ticker simply invokes
`schedule:run`; `withoutOverlapping()` and `onOneServer()` keep using Laravel's cache locks.

## Native (non-Docker) build

For a Linux host with PHP, Composer, zip, Rust and a static PHP build:

```bash
# 1. Build the Laravel bundle (composer install --no-dev inside dist/bundle)
./packaging/build-bundle.sh            # -> dist/app.zip + dist/app.sha256 + manifest.json

# 2. Build the supervisor
cargo build --locked --release

# 3. Run (external env + state dir)
APP_ZIP=./dist/app.zip PHP_BIN=/path/to/static/php STATE_DIR=./data \
APP_ENV_FILE=./demo.env HTTP_LISTEN=0.0.0.0:8080 \
./target/release/laravel-runtime-supervisor
```

## Laravel Cloud

Build the Linux x86_64 binary from the repository root with
`bash packaging/build-cloud.sh`. It embeds the production Laravel ZIP and static PHP
8.3.32. Use `/var/www/bin/laravel-runtime-supervisor` as the Laravel Cloud start command.
The runtime binds to `[::]:$PORT` and loads Laravel settings from the process environment.
It materializes PHP and the bundle in a private directory on executable temporary
storage. Keep uploaded files and thumbnails in external storage for any deployment
where they must survive restarts.

Attach a dedicated **schema** on an existing MySQL cluster and let Laravel Cloud
provide `DATABASE_URL`. Set `DB_CONNECTION=mysql`,
`LARAVEL_RUNTIME_EXPECTED_DATABASE` to the exact schema name, `APP_ENV=production`,
`APP_DEBUG=false`, a unique `APP_KEY`, `LOG_CHANNEL=stderr`, `QUEUE_CONNECTION=database`
and `CACHE_STORE=database`. The schema check runs before Laravel uses the connection.
Use a single app replica with Cloud-managed scheduling disabled. Rust starts Laravel's
workers and scheduler. Run `BASE=https://<app-domain> python3 cloud_smoke_test.py`
to verify HTTP, a queued image resize, and a minute-by-minute schedule heartbeat.

`QUEUE_WORKERS=10` starts ten PHP workers for the configured queue. To have workers
listen to ten named queues, set `QUEUE_NAME` to a comma-separated list and dispatch
jobs to those names. Laravel checks them in the configured priority order. The pool
shares the list, so ten names and ten worker processes are independent settings.

For dedicated workers, set `QUEUE_POOLS=image=4,default=4,high=2` in the supervisor's
process environment. In the demo Compose stack, run
`QUEUE_POOLS=image=4,default=4,high=2 docker compose up --build`. Each pool consumes
its own queue on `QUEUE_CONNECTION`. Dispatch to that name, for example
`ResizeImageJob::dispatch($id, $sample)->onQueue('image')`. A count of zero starts
no workers for that pool. A nonempty `QUEUE_POOLS` takes precedence over
`QUEUE_NAME` and `QUEUE_WORKERS`. Restart the supervisor after changing the allocation.

## Resize image queue demo

`POST /api/jobs/resize` creates a `resize_jobs` row and dispatches `ResizeImageJob` to the
Redis queue, returning **202** with the job id. The worker decodes one of the fixed JPEGs in
`resources/samples`, scales the longest edge to 320 px preserving aspect ratio, writes
`storage/app/thumbnails/<id>.jpg`, and records server timestamps (`received_ms`,
`started_ms`, `finished_ms`), `resize_ms`, dimensions and status. `GET /api/jobs/{id}`
reports progress/result and `GET /api/jobs/{id}/thumbnail` downloads the JPEG.

```bash
curl -s -X POST localhost:8080/api/jobs/resize -H 'content-type: application/json' -d '{"sample":"landscape-1600x1200.jpg"}'
# -> 202 {"job_id":"...","status":"queued",...}
curl -s localhost:8080/api/jobs/<job_id>
curl -s -o thumb.jpg localhost:8080/api/jobs/<job_id>/thumbnail && file thumb.jpg
```

## A/B benchmark: Nginx + PHP-FPM vs Rust bridge + warm PHP

Two isolated Compose stacks run **one at a time** on the same host, each with its own MySQL,
Redis, network and volumes:

- **Stack A** (`deploy/bench/compose.a.yml`): Nginx + PHP-FPM (8 children) + 2 native
  `queue:work` containers.
- **Stack B** (`deploy/bench/compose.b.yml`): the Rust supervisor with **8 warm PHP CLI web
  workers** + 2 native `queue:work` containers (separate, so per-tier limits match A).

Fairness controls: same Laravel source, `ResizeImageJob`, fixed samples, GD settings,
Redis/MySQL, 2 queue workers, and the **same static-php-cli 8.3.32 “common” build** (GD 2.1.0,
libjpeg 6b) — A serves it through FPM, B through the warm CLI bridge. Per-stack caps: web tier
2.5 CPU, queue tier 2×1 CPU, ~2.25 GiB total. Laravel Redis blocking pop
(`REDIS_QUEUE_BLOCK_FOR=1`) plus `--sleep=0` removes the 1 s poll floor so web-runtime
differences actually show up in completion time. k6 uses fixed-arrival-rate executors; the
server-side `resize_jobs` timestamps produce queue-wait, resize and end-to-end percentiles.

```bash
./bench/run-bench.sh both      # build + measure A then B, write bench/results/summary.md
KEEP=1 ./bench/run-bench.sh a  # keep stack A running afterwards
```

Requires `k6` on the load-generator host (defaults hit the published ports `18081`/`18082`).
Measured environment: Apple Silicon (Darwin arm64), Docker 29.8.2, Docker VM 14 CPUs / 16 GiB,
linux/arm64 containers. Raw k6 + server output lives in `bench/results/`; the full generated
table is [`bench/results/summary.md`](bench/results/summary.md).

Headline (p50/p95/p99):

- **HTTP control `/api/echo`** — A: 42/51/59 ms at 25/s, then saturates at 100/s (4.8 s p50,
  755 dropped) and 300/s (12.7 s p50, 3357 dropped). B: 3.1/4.6/7.4 ms at 25/s and still
  1.2/4.0/21 ms at 300/s, zero dropped.
- **Resize dispatch** — A: 63 ms at 4/s, saturates at 60–120/s (3.9–9.7 s p50, hundreds
  dropped). B: 16 ms at 4/s, 5.8 ms p50 / 37 ms p95 at 120/s, zero dropped.
- **Completion throughput** — at 60/s offered: A 34.8 done/s (269 dropped) vs B 58.7 done/s
  (0 dropped). At 120/s: A 34.2/s (1227 dropped) vs B 73.1/s (0 dropped, 989 backlog drained
  in 12.3 s).
- **Low load (4–20/s)** both keep up and end-to-end is similar (~35–70 ms), dominated by GD +
  queue: the web speedup is real but small compared with resize work.
- **Measured at 120/s resize** — A php-fpm ≤226% CPU / 213 MiB (saturated at its 2.0 CPU cap);
  B web app 28% / 502 MiB, each queue worker ~77–80% / ~78 MiB.

The warm-worker bridge avoids per-request Laravel bootstrap. At low load, queue wait and
GD time account for most of the server-side completion time. At higher loads, PHP-FPM's web
tier saturated and k6 could start fewer iterations within the configured load window.
The server-side completion percentiles describe received jobs and start at server receipt.
At 120/s offered, that p95 was 136 ms for A and 11,832 ms for B, where more accepted jobs
waited in the Redis queue. These are local Redis benchmark results for this configuration.

## Scope and next steps

- Web requests are served by a pool of `WEB_WORKERS` warm PHP workers (default 1; the A/B
  benchmark uses 8). Queue workers are separate processes (`QUEUE_WORKERS`), so long jobs
  never block web.
- Queue consumption uses native `queue:work`; the requirement’s “Rust reserves Redis jobs
  directly” is intentionally left as the next step. The IPC/worker-adapter seam and the
  native control path are in place to compare against.
- `app.zip` is an external bundle (hot-swappable by changing the ZIP and restarting); the
  content-addressed release directory and generation-ready layout support zero-downtime
  updates in a later iteration.
