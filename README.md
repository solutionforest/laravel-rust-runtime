# Laravel + Rust supervisor PoC — Web + Queue + Schedule from one ZIP

**Status: proof of concept.** The demo runs Laravel Web, Queue and Schedule on
Linux, and the embedded build has run on Laravel Cloud. Validate your application's
dependencies and behavior before switching its deployment to this runtime.

| Workload | Verified behavior | When to use it |
| --- | --- | --- |
| Laravel Web | Docker smoke tests passed 72/72 checks in both basic and Octane mode. The embedded Cloud demo served Laravel through the Rust bridge. | Use Octane for warm Laravel Web when the application supports it and ships the dependency. It provides Laravel's request lifecycle and cleanup hooks. |
| Laravel Queue and Schedule | Native Artisan commands ran with Web disabled in a local static-PHP and SQLite test. The Docker demo also exercises Redis queues and per-queue worker counts. | Use the supervisor to package and manage background processes together. Octane is optional for Web and unnecessary for these Artisan commands. |
| WordPress | The experimental FastCGI implementation in [PR #9](https://github.com/solutionforest/laravel-rust-runtime/pull/9) passed 16/16 Docker smoke checks. | Useful for supervising PHP-FPM from Rust. The benchmark found similar dynamic WordPress capacity to Nginx + PHP-FPM. |

The demo keeps Laravel's `dispatch()`, job classes, retries, failed jobs and
Schedule definitions. The build script targets `demo-app/`, and the demo bootstrap
handles the external env file and storage path. The Web bridge serves `/assets/*`
directly. Bundles for other applications need matching PHP extensions and
verification of their public files and request handling.

## Measured performance

| Local Laravel workload | Nginx + PHP-FPM | Rust + warm PHP | FrankenPHP + Octane |
| --- | ---: | ---: | ---: |
| HTTP echo at 25 requests/s, p95 | 40.6 ms | 4.5 ms | 5.9 ms |
| Resize at 60 jobs/s offered, completed jobs/s | 34.77 | 58.02 | 57.91 |
| Resize at 120 jobs/s offered, completed jobs/s | 34.16 | 82.09 | 102.43 |
| Resize at 120 jobs/s offered, peak web app memory (PHP-FPM for Nginx) | 213 MiB | 502 MiB | 143 MiB |

The three-way test used local Compose stacks and native Laravel Redis workers.
The FrankenPHP stack used a different PHP/GD build. Review the
[benchmark method](#abc-benchmark-method-and-results) and queue backlog before
comparing the completion rates.

In the [WordPress FastCGI experiment](https://github.com/solutionforest/laravel-rust-runtime/pull/9),
both HTTP frontends sustained about 100 requests/s for dynamic WordPress in the
tested configuration, with PHP-FPM CPU at its limit. At 10,000 offered static
requests/s, p95 was 0.2 ms for Nginx and 26 ms for Rust under the same 0.5 CPU
frontend limit. Page caching or FPM capacity is more relevant for WordPress
throughput.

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
docker compose up --build
# or: ./run.sh
# port 8080 busy? APP_PORT=18080 docker compose up --build
```

Then open <http://localhost:8080>.

What happens on boot (see `docker compose logs -f app`):

1. Rust hashes `app.zip` (SHA-256), extracts it once to `/data/releases/<digest>/`, and
   reuses that directory on restart.
2. The isolated demo explicitly sets `RUN_MIGRATIONS=true` so Rust can initialize MySQL.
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

`smoke_test.py` covers HTML, assets, JSON, queues and retries, resize output and
scheduled heartbeats. It also checks account A → account B → guest on one web
worker, multipart uploads, recycling, queue-worker respawn and bundle reuse.
The [recorded run](https://github.com/solutionforest/laravel-rust-runtime/pull/8)
passed 72/72 checks per mode.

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
  backoff; runs migrations before workers when enabled; installs SIGTERM/SIGINT handling that forwards
  to children (SIGTERM, then SIGKILL after a grace period).

### PHP web worker and warm-mode isolation (`bridge/web-worker.php`)

Boots Laravel once (`vendor/autoload.php` + `bootstrap/app.php` + `Kernel::bootstrap()`),
then loops over the Unix socket. Each frame becomes a Symfony/Laravel `Request`, handled by
`Illuminate\Contracts\Http\Kernel::handle()`, and the status/headers/body are framed back.

The worker prepares a new request and resets selected Laravel state after handling it.

- **Cookies** from the `Cookie` header go into `Request::create(..., $cookies, ...)`, so
  Laravel can decrypt the session cookie and restore the logged-in user.
- **Forms/uploads**: `application/x-www-form-urlencoded` bodies are parsed into request
  parameters; `multipart/form-data` is parsed into fields plus `UploadedFile` objects
  (test mode) written to a worker temp dir and deleted after the request. Bodies are capped
  at the Rust 16 MiB limit.
- **Client data**: Rust passes the client IP and scheme (from `X-Forwarded-For` /
  `X-Forwarded-Proto`, falling back to `127.0.0.1` / `http`); PHP sets `REMOTE_ADDR`,
  `HTTPS`, `SERVER_PORT` and `REQUEST_SCHEME` accordingly.
- **Cleanup in `finally`**: `terminate()`, `forgetScopedInstances()`, `auth->forgetGuards()`,
  session store, locale, cookie queue and the URL generator request are reset even when a
  request throws.
- **Recycling**: `WEB_MAX_REQUESTS` (default 500, `0` = unlimited) makes a worker answer N
  requests, mark the last frame `retiring` and exit. Rust drops that connection instead of
  returning it to the pool, and the supervisor starts a replacement; the pool's stale-write
  retry means the request is not answered with a 502.

**Supported / not guaranteed.** Cookies, sessions/auth, urlencoded forms, multipart uploads
(≤16 MiB), locale reset, queued cookies, multiple `Set-Cookie` headers, and forwarded client
IP/scheme are covered by the CI isolation suite. Application-level static/global state,
long-lived singletons or anything that assumes a fresh PHP process are **not** guaranteed: a
warm worker reuses the booted app. Test a login-heavy app with account A → account B → guest.
If an upstream proxy already sends `X-Forwarded-*`, configure Laravel `TrustProxies` to match;
Rust translates those headers into the CGI server variables above.

`/test/*` endpoints used by the isolation test are registered only when `APP_ENV` is not
`production`. `./smoke-test.sh` generates `.smoke.env` (`APP_ENV=local`), pins
`WEB_WORKERS=1`, and runs the isolation checks through that single warm worker.

### Octane for warm Laravel Web (`WEB_MODE`)

Prefer Octane for warm Web on compatible Laravel applications because the worker
uses Octane's request sandbox and cleanup listeners. `WEB_MODE=auto|basic|octane`
defaults to `auto`. With `auto`, the worker uses
**Laravel Octane** when `laravel/octane` is installed and falls back to the built-in
basic reset otherwise. `basic` forces the built-in reset. To resolve to Octane,
the deployment bundle must include the package.
The supervisor passes the mode to the worker, logs it, and `/healthz` exposes both
`web_mode` (configured) and `web_mode_resolved` (for example `octane v2.27.0`).

Octane is a **test/build-only** dependency (`require-dev`, pinned `2.27.0`). Production and
Cloud builds use `composer install --no-dev`, so the bridge stays on `basic` unless an app
explicitly ships Octane. In Octane mode each request runs through `Laravel\Octane\Worker`:
a cloned sandbox application plus Octane's lifecycle/cleanup listeners; the IPC frames are
adapted through a custom `Laravel\Octane\Contracts\Client` implementation.

Run the full isolation suite in both modes (CI does this):

```bash
SMOKE_WEB_MODES=basic,octane ./smoke-test.sh
```

Octane does not automatically make this demo faster. k6 `POST /api/echo`, 8 warm workers,
same caps (`./bench/run-web-mode.sh`):

| rate/s | basic p50/p95/p99 ms | basic app CPU / RAM | octane p50/p95/p99 ms | octane app CPU / RAM |
|---:|---:|---:|---:|---:|
| 25 | 3.9/4.8/8.3 | 41% / 534 MiB | 4.5/6.1/9.8 | 13% / 541 MiB |
| 100 | 3.3/4.7/16.8 | 34% / 540 MiB | 3.8/5.3/12.8 | 40% / 544 MiB |
| 300 | 1.3/2.6/18.7 | 44% / 548 MiB | 1.4/2.7/18.6 | 54% / 557 MiB |

Latency and RAM are effectively the same; Octane mainly provides Laravel's first-party
request lifecycle and state hooks, not a speedup for this simple app. App-level
static/global state is still not guaranteed to be isolated in either mode.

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

## Run Queue and Schedule without Web

Keep the existing Web deployment and use the supervisor to manage native Artisan
workers and the minute ticker together. This simplifies deployment and restart
handling. Queue throughput still depends on Laravel's workers, the queue backend
and the jobs themselves.

```bash
APP_ZIP=./dist/app.zip PHP_BIN=/path/to/static/php STATE_DIR=./data \
  APP_ENV_FILE=/path/to/app.env QUEUE_CONNECTION=redis \
  WEB_WORKERS=0 QUEUE_POOLS=image=4,default=4,high=2 SCHEDULE_ENABLED=true \
  ./target/release/laravel-runtime-supervisor
```

`WEB_WORKERS=0` disables PHP web workers, the web socket and HTTP, including
`/healthz`. For a container deployment, omit the Web port mapping and disable any
HTTP health probe. A worker-only ZIP can omit `bridge/web-worker.php` and still
needs `artisan`, `bootstrap/app.php`, and `vendor/autoload.php`. The build helper
below still packages the demo app. Supply a bundle built for the target app and
match its PHP and extension requirements.

Prepare the database separately. Set `RUN_MIGRATIONS=true` only for an intended
startup migration, such as on a fresh demo database. For queue-only replicas set
`SCHEDULE_ENABLED=false`. Enable scheduling on one replica, or use Laravel's
shared-cache `onOneServer()` on tasks that should run once. Keep Horizon if the
deployment relies on its dashboard or balancing.

## Native (non-Docker) build

For a Linux host with PHP, Composer, zip, Rust and a static PHP build:

```bash
# 1. Build the Laravel bundle (composer install --no-dev inside dist/bundle)
./packaging/build-bundle.sh            # -> dist/app.zip + dist/app.sha256 + manifest.json

# 2. Build the supervisor
cargo build --locked --release

# 3. Run with a prepared database (external env + state dir)
APP_ZIP=./dist/app.zip PHP_BIN=/path/to/static/php STATE_DIR=./data \
APP_ENV_FILE=./demo.env HTTP_LISTEN=0.0.0.0:8080 \
./target/release/laravel-runtime-supervisor
```

## Laravel Cloud

Build the Linux binary on x86_64 or ARM64 from the repository root with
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
Apply migrations before the first deployment, or set `RUN_MIGRATIONS=true` to
initialize the dedicated demo schema at startup.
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

## A/B/C benchmark method and results

Three isolated Compose stacks run **one at a time** on the same host, each with its own MySQL,
Redis, network and volumes:

- **Stack A** (`deploy/bench/compose.a.yml`): Nginx + PHP-FPM (8 children) + 2 native
  `queue:work` containers.
- **Stack B** (`deploy/bench/compose.b.yml`): the Rust supervisor with **8 warm PHP CLI web
  workers** + 2 native `queue:work` containers.
- **Stack C** (`deploy/bench/compose.c.yml`): **FrankenPHP v1.14.1 + Laravel Octane** with 8
  long-lived workers + 2 native `queue:work` containers.

Fairness controls: same Laravel source, `ResizeImageJob`, fixed JPEG samples, Redis/MySQL,
8 web workers, 2 queue workers, isolated DB/cache per stack, and matching per-tier caps
(web 2.5 CPU / 1.28 GiB, queue 2×1 CPU / 512 MiB). Laravel Redis blocking pop
(`REDIS_QUEUE_BLOCK_FOR=1`) plus `--sleep=0` removes the 1 s poll floor. k6 fixed-arrival-rate
executors drive both `POST /api/echo` and `POST /api/jobs/resize`; queue-wait, resize and
end-to-end percentiles come from server timestamps.

Runtime differences (recorded in `bench/results/<stack>/env.txt`):

- **A/B**: static-php-cli **PHP 8.3.32** CLI, NTS, bundled **GD 2.1.0**, no OPcache. A serves it
  through PHP-FPM, B through the Rust Unix-socket bridge.
- **C**: FrankenPHP's **PHP 8.3.37 ZTS** with **OPcache** and a system-built **GD 2.1.0**;
  requests run in Octane's long-lived lifecycle. C is therefore not byte-identical to A/B,
  which matters for absolute resize time.

```bash
./bench/run-bench.sh all       # A, B then C (isolated), writes bench/results/summary.md
KEEP=1 ./bench/run-bench.sh c  # stack C only
```

Requires `k6`; default ports `18081` (A), `18082` (B), `18083` (C). Measured environment:
Apple Silicon (Darwin arm64), Docker 29.8.2, Docker VM 14 CPUs / 16 GiB, linux/arm64
containers, k6 on the same host. Raw outputs: `bench/results/`; generated table:
[`bench/results/summary.md`](bench/results/summary.md).

Both warm Web stacks had zero dropped iterations in the 300 requests/s echo
test. At 120 resize requests/s offered, k6 dropped 1,228 iterations against A.
At the end of that window, B had 747 jobs pending and C had 320. The
server-side completion percentiles cover jobs received by the application.
Use the dropped iterations and backlog when interpreting the percentiles.

## Scope and next steps

- Web and queue workers run in separate processes. `WEB_WORKERS` defaults to one.
  The Laravel benchmark uses eight.
- Queue consumption uses native `queue:work`; the requirement’s “Rust reserves Redis jobs
  directly” is intentionally left as the next step. The IPC/worker-adapter seam and the
  native control path are in place to compare against.
- Change the external `app.zip` and restart to load a new release. Live bundle
  reload and zero-downtime switching remain future work.
