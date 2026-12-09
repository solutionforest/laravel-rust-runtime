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

`smoke_test.py` covers 28 assertions: HTML/asset/JSON echo through the Rust→PHP bridge,
basic job, retry-then-succeed, `failed_jobs`, long-job non-blocking web, scheduled
heartbeat increments, queue-worker respawn after `SIGKILL`, and bundle reuse after an
app restart.

Result from this workspace (final image): **28/28 checks passed**.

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
==== 28/28 checks passed ====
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
cd supervisor && cargo build --release

# 3. Run (external env + state dir)
APP_ZIP=../dist/app.zip PHP_BIN=/path/to/static/php STATE_DIR=./data \
APP_ENV_FILE=../demo.env HTTP_LISTEN=0.0.0.0:8080 \
./target/release/laravel-runtime-supervisor
```

## Scope and next steps

- Web requests are serialized through one warm PHP worker in this PoC (queue is a separate
  process, so long jobs never block web). The pool design is a fixed warm floor per role and
  would be extended to multiple web workers for throughput.
- Queue consumption uses native `queue:work`; the requirement’s “Rust reserves Redis jobs
  directly” is intentionally left as the next step. The IPC/worker-adapter seam and the
  native control path are in place to compare against.
- `app.zip` is an external bundle (hot-swappable by changing the ZIP and restarting); the
  content-addressed release directory and generation-ready layout support zero-downtime
  updates in a later iteration.
