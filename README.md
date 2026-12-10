# Laravel + Rust Supervisor PoC — Web + Queue + Schedule from One ZIP

[![CI](https://github.com/solutionforest/laravel-rust-runtime/actions/workflows/ci.yml/badge.svg)](https://github.com/solutionforest/laravel-rust-runtime/actions/workflows/ci.yml)
[![Live Cloud Demo](https://img.shields.io/badge/Live%20Demo-Laravel%20Cloud-FF2D20?logo=laravel&logoColor=white)](https://laravel-rust-runtime-demo-mcihos.laravel.cloud/)
[![Status: Proof of Concept](https://img.shields.io/badge/Status-Proof%20of%20Concept-orange)](#highlights)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

> [!IMPORTANT]
> **Proof of Concept (PoC)** — This repository proves that a Rust supervisor can bundle and run a Laravel application (**Web + Queue + Schedule**) from a single `app.zip` and static PHP binary, plus optionally front PHP-FPM over FastCGI for WordPress. It is **not** a drop-in production runtime; validate your app's PHP extensions, public assets, and stateful code before deploying.

> [!TIP]
> **Live Cloud Demo:** [**https://laravel-rust-runtime-demo-mcihos.laravel.cloud/**](https://laravel-rust-runtime-demo-mcihos.laravel.cloud/) · [Supervisor `/healthz`](https://laravel-rust-runtime-demo-mcihos.laravel.cloud/healthz)
> Running the single embedded Linux binary (Rust supervisor + static PHP 8.3.32 + bundled Laravel 12 demo) on Laravel Cloud with live Web, Queue, and Schedule execution.

## Highlights

- **Primary benefit — simpler Laravel deployment and operations:** Bundle Laravel and static PHP together so **one Rust supervisor** manages startup, process supervision, per-queue worker quotas, crash auto-restart, and minute scheduling for **Web + Queue + Schedule** — with no Nginx, PHP-FPM, `supervisord`, or Linux `cron`. Native `dispatch()`, Job classes, retries, `failed_jobs`, and `Schedule` definitions stay untouched while DB, Redis, and secrets remain external.
- **Most practical starting point — Queue + Schedule (`WEB_WORKERS=0`):** Keep your existing Laravel Web stack untouched and run one background service for native `php artisan queue:work` (with dedicated `QUEUE_POOLS`) and `php artisan schedule:run`. No Octane required; job speed still depends on Laravel and your backend, while operations drop separate worker and cron setups.
- **10–14× lower HTTP echo latency than PHP-FPM:** Warm PHP workers cut `/api/echo` p95 from **40.6 ms** (Nginx + PHP-FPM at 25 req/s) to **4.5 ms**, sustain **300 req/s at ~2.5 ms p95 with zero drops**, and lift queued image-resize throughput from **34 to 82 jobs/s** at 120 jobs/s offered.
- **Recommend Laravel Octane for warm Web (`WEB_MODE=octane`):** Provides Laravel's official per-request sandbox container and cleanup listeners at effectively identical latency and RAM to `basic`. For production Laravel Web deployments, **FrankenPHP + Laravel Octane** remains the recommended option (lower web RAM: **143 MiB vs 502 MiB**, higher saturation throughput, and first-party support).
- **WordPress works via FastCGI (`WEB_KIND=fastcgi`), with no speed edge over Nginx:** Passes **16/16** smoke checks on WordPress 6.8.3 + PHP-FPM, but matches Nginx at **~100 req/s** dynamic FPM saturation (and trails Nginx at 10k static req/s under a 0.5 CPU cap). Treat it as a single-supervisor ops experiment, not a WordPress speedup.
- **All tests run on GitHub-hosted runners (`ubuntu-latest`):** Rust unit tests, worker-only (`WEB_WORKERS=0`) checks, the embedded Cloud binary build, 72/72 Laravel smoke + isolation checks (`basic` + `octane`), and 16/16 WordPress FastCGI checks run automatically in [GitHub Actions](https://github.com/solutionforest/laravel-rust-runtime/actions/workflows/ci.yml).

## Possible use cases

Where this architecture actually fits (as a pattern to evaluate or build on):

1. **Drop-in background worker for existing Laravel apps (`WEB_WORKERS=0`)**
   Keep your current Laravel Web stack untouched (no Octane migration needed) and deploy one lightweight Rust supervisor to manage `php artisan queue:work` pools (`QUEUE_POOLS=image=4,default=4,high=2`) and `php artisan schedule:run`. Works with `database` or `redis` queues without installing `supervisord` or system `cron`.
2. **Single-artifact Laravel deployment for internal tools, small-to-medium apps, or PaaS**
   Run Web + Queue + Schedule from one Linux binary (or one container + `app.zip` + external `.env`) with no separate Nginx, PHP-FPM, worker, or cron containers to wire up — as demonstrated in the [live Laravel Cloud demo](https://laravel-rust-runtime-demo-mcihos.laravel.cloud/).
3. **Self-hosted, on-premise, or edge distribution of a Laravel product**
   Ship a reproducible, SHA-256-verified `app.zip` (or single embedded binary with static PHP 8.3.32) to customer servers or edge Linux hosts without requiring ops teams to install matching PHP versions, extensions, Composer, Nginx, or cron jobs.
4. **High-frequency webhook / API ingestion into background queues (`WEB_MODE=octane`)**
   Accept bursty HTTP traffic through warm PHP workers without per-request Laravel bootstrap latency while keeping heavy work (image processing, exports, notifications) isolated in separate native queue worker processes.
5. **Single-supervisor FastCGI edge for legacy PHP / WordPress (`WEB_KIND=fastcgi`)**
   Consolidate HTTP routing, static assets, security rules (blocking dotfiles and PHP in uploads), and PHP-FPM crash supervision into one binary — or use the Rust front end as a base for custom edge middleware such as full-page caching or rate limiting.

**When to pick something else:**
- Need a production-ready warm Laravel Web server with lower web RAM and first-party support → use **FrankenPHP + Laravel Octane**.
- Rely on a queue dashboard, wait-time metrics, and auto-balancing on Redis → use **Laravel Horizon** (or pair Horizon with Rust handling Web/Schedule via `QUEUE_WORKERS=0`).
- Want faster dynamic WordPress without caching → add a **CDN / full-page cache** and scale PHP-FPM rather than swapping Nginx for Rust FastCGI.

## How it compares to Laravel Horizon

Queue worker supervision overlaps with [Laravel Horizon](https://laravel.com/docs/12.x/horizon),
because both start per-queue workers and respawn processes that exit. The difference is scope
and observability:

| Capability | Rust supervisor (this repo) | Laravel Horizon |
| --- | --- | --- |
| **Managed processes** | **Whole Laravel runtime:** Web + Queue + Schedule (startup, respawn, graceful shutdown) | **Redis queues only** |
| **Queue drivers** | Any native Laravel driver (`redis`, `database`, etc.) via `artisan queue:work` | Redis only |
| **Worker allocation** | Fixed quotas per queue (`QUEUE_POOLS=image=4,default=4,high=2`) | Auto-balancing strategies |
| **Dashboard & metrics** | Logs (`stdout`/`stderr`) + `/healthz` JSON | Web dashboard, throughput/wait metrics, retry UI |
| **External dependencies** | DB, Redis, and secrets remain external; PHP/Laravel still executes requests and jobs | Requires Redis + external process supervisor (`supervisord` / systemd) |

**Can you use both together?** Yes. If you rely on Horizon's dashboard and auto-balancing,
keep Horizon as a dedicated queue service and disable queue workers on the Rust supervisor
(`QUEUE_WORKERS=0` with `QUEUE_POOLS` unset) so Rust handles Web and/or Schedule only. Avoid
consuming the same queue from both at once so Horizon can observe every job it processes.

## Workload summary

| Workload | Verified behavior | Recommendation |
| --- | --- | --- |
| **Laravel Web** | **Works.** 72/72 Docker smoke + isolation checks pass in both `basic` and `octane` modes; [live embedded Cloud demo](https://laravel-rust-runtime-demo-mcihos.laravel.cloud/) serves Laravel through the Rust bridge. | Use **Octane** (`WEB_MODE=octane`) for warm Web on compatible apps for Laravel's official request sandbox and cleanup hooks. For production Web, prefer **FrankenPHP + Laravel Octane**. |
| **Laravel Queue & Schedule** | **Works.** Native `queue:work` (with per-queue `QUEUE_POOLS`) and wall-clock `schedule:run` verified in Docker and in headless `WEB_WORKERS=0` mode (`worker_only_test.py`). | Good fit when you want one lightweight binary replacing `supervisord` + `cron`. **No Octane required.** Keep Laravel Horizon if you rely on its dashboard or auto-balancing. |
| **WordPress (FastCGI)** | **Works.** [`WEB_KIND=fastcgi`](#optional-fastcgi-mode-web_kindfastcgi--wordpress-demo) passes 16/16 Docker smoke checks (fresh install, wp-admin login, permalinks, REST API, uploads, FPM respawn). | Useful only as a single-supervisor deployment experiment. Benchmarks show **no performance advantage over Nginx + PHP-FPM**; use page caching/CDN or scale FPM for WordPress speed. |

The demo keeps Laravel's native `dispatch()`, job classes, retries, `failed_jobs`, and `Schedule` definitions. Known PoC boundaries: `packaging/build-bundle.sh` targets `demo-app/`, the demo `bootstrap/app.php` reads `APP_ENV_FILE` / `APP_STORAGE_PATH`, and the Laravel Web bridge serves only `/assets/*` directly. Bundles for other apps need matching PHP extensions and verification of public files and request isolation.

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

In the [WordPress FastCGI benchmark](#wordpress-benchmark-w-a-nginxfpm-vs-w-b-rustfastcgifpm),
both HTTP frontends sustained about **100 requests/s** for dynamic WordPress in the
tested configuration, with PHP-FPM CPU at its limit. At 10,000 offered static
requests/s, p95 was **0.2 ms** for Nginx and **26 ms** for Rust under the same 0.5 CPU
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

## Automated tests and CI

All test suites run automatically on **GitHub-hosted `ubuntu-latest` runners** in
[`.github/workflows/ci.yml`](.github/workflows/ci.yml):

| CI job | Command | What it verifies |
| --- | --- | --- |
| **Rust unit + worker-only** | `cargo test --locked` · `python3 -m unittest worker_only_test.py -v` | 17 Rust supervisor unit tests (queue pools, forwarded-header trust, FastCGI routing/security, error sanitization) + headless `WEB_WORKERS=0` launch with/without `RUN_MIGRATIONS=true`. |
| **Embedded Cloud build** | `bash packaging/build-cloud.sh` | Downloads verified static PHP 8.3.32 (`x86_64`), builds `dist/app.zip`, checks Composer platform reqs, and compiles the `--features embedded` release binary. |
| **Laravel Docker smoke (`basic` + `octane`)** | `SMOKE_WEB_MODES=basic,octane ./smoke-test.sh --down` | 72/72 end-to-end checks per mode: HTML/assets/JSON IPC, retries, `failed_jobs`, long jobs, resize pipeline, minute heartbeats, A → B → guest isolation, uploads, `WEB_MAX_REQUESTS` recycling, `SIGKILL` respawn, and release cache reuse. |
| **WordPress FastCGI Docker smoke** | `./deploy/wordpress/smoke.sh --down` | 16/16 checks: fresh DB install, homepage + static CSS, wp-admin login with multiple `Set-Cookie`, pretty permalinks, REST API post, multipart upload, uploads `.php` 403 block, and PHP-FPM crash respawn. |

Run the Laravel Docker acceptance suite locally:

```bash
./smoke-test.sh                              # basic mode; leaves stack running on :8080
SMOKE_WEB_MODES=basic,octane ./smoke-test.sh --down  # both modes, then tear down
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
- **Client data**: Rust passes the client IP and scheme; PHP sets `REMOTE_ADDR`,
  `HTTPS`, `SERVER_PORT` and `REQUEST_SCHEME` accordingly. By default these are the TCP
  peer address and `http`, because clients can forge `X-Forwarded-*` headers. Behind a
  reverse proxy that appends to them (Laravel Cloud, a load balancer, a CDN), set
  `TRUST_FORWARDED_HEADERS=true`. Rust then uses the right-most `X-Forwarded-For` entry and
  `X-Forwarded-Proto`. The same setting applies to the FastCGI mode.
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
Rust leaves the original `X-Forwarded-*` headers on the request, so Laravel's own
`TrustProxies` middleware still works when `TRUST_FORWARDED_HEADERS` is off. Do not enable
it when clients reach Rust directly, or any client can choose its own IP address.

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

### Optional FastCGI mode (`WEB_KIND=fastcgi`) — WordPress demo

For PHP applications that are not Laravel, the supervisor can run in **FastCGI mode**: Rust is
the only public HTTP entry, speaks FastCGI to a supervised foreground **PHP-FPM** process over a
private Unix socket, and PHP executes a real per-request script. This is intentionally different
from the warm Laravel bridge: FPM reuses processes, but WordPress still loads its own `index.php`
on every request.

Routing rules:

- an existing non-PHP file under the docroot → served directly by Rust as a static asset;
- an existing `.php` file under the docroot → executed through FastCGI;
- a `.php` file under `wp-content/uploads/` → **403** (uploads are data only);
- directories → their `index.php` / `index.html`; missing paths → root `index.php`
  (WordPress permalinks). The original URI, query string and body are preserved, redirects and
  repeated `Set-Cookie` headers pass through, and multipart uploads go straight to PHP.

The demo lives in `deploy/wordpress/` and uses a pinned **`wordpress:6.8.3-php8.3-fpm`** image
(the build asserts `mysqli` and `gd` exist), MySQL 8.4, and separate data volumes. PHP-FPM runs
8 workers on `/data/runtime/php-fpm.sock`; Rust supervises and restarts it when it dies.

```bash
./deploy/wordpress/smoke.sh          # reset + build + start + 16 checks
./deploy/wordpress/smoke.sh --down   # tear down afterwards
# manual: docker compose -p wordpress-demo -f deploy/wordpress/compose.yml up -d --build
```

Open <http://127.0.0.1:18090> (the smoke installs `admin` / `AdminPass123!`). Local verification:
**16/16** WordPress checks — fresh DB install, homepage + theme CSS, wp-admin login with multiple
`Set-Cookie`, unauthenticated redirect, pretty permalink, REST post creation, multipart image
upload served as static data, uploads PHP blocked, and PHP-FPM kill → supervisor respawn. The
existing Laravel suite still passes **72/72 basic** and **72/72 octane**.

#### WordPress benchmark: W-A (Nginx+FPM) vs W-B (Rust+FastCGI+FPM)

Both stacks use the **same** `wordpress:6.8.3-php8.3-fpm` image (PHP 8.3.28), the same
PHP-FPM pool (`pm.max_children=8`), the same OPcache settings, a 2.5 CPU / 1.28 GiB web tier
(W-A: nginx 0.5 + FPM 2.0; W-B: Rust 0.5 + FPM 2.0) and their own MySQL 8.4 + volumes. Only the
HTTP entry differs. W-B runs its FPM as a sibling service (`MANAGE_PHP_FPM=false`) so Rust and
FPM can be measured separately, exactly like W-A. Data: **200 posts, 5 comments each, 20
categories, pretty permalinks**, no page-cache plugin.

```bash
./bench/run-wordpress.sh             # full W-A then W-B sweep + summary
./bench/run-wordpress.sh a           # one stack only
WP_RATES=10,50,100,200 WP_ADMIN_RATES=5,10,20 WP_DURATION=12s ./bench/run-wordpress.sh
```

Environment: Apple Silicon (Darwin arm64), Docker 29.8.2, Docker VM 14 CPUs / 16 GiB,
linux/arm64 containers, k6 on the host, one stack at a time. Raw k6 output and per-container
peaks are in `bench/results/wordpress/`; the full table is
[`bench/results/wordpress/summary.md`](bench/results/wordpress/summary.md).

p95 latency (ms), actual requests/s and k6 dropped iterations:

| scenario | rate/s | W-A p95 | W-B p95 | W-A rps | W-B rps | W-A drop | W-B drop |
|---|---:|---:|---:|---:|---:|---:|---:|
| static CSS | 10 / 100 / 200 | 1.2 / 0.9 / 0.8 | 1.4 / 0.9 / 0.9 | 10 / 100 / 200 | 10 / 100 / 200 | 0 / 0 / 0 | 0 / 0 / 0 |
| home | 10 / 100 | 32.3 / 28.9 | 34.5 / 26.7 | 10 / 100 | 10 / 100 | 0 / 0 | 0 / 0 |
| home | 200 | 6257 | 6165 | 96.3 | 98.2 | 642 | 601 |
| post | 10 / 50 | 33.1 / 27.5 | 36.4 / 29.2 | 10 / 50 | 10 / 50 | 0 / 0 | 0 / 0 |
| post | 100 / 200 | 631 / 6277 | 732 / 6981 | 91.6 / 94.2 | 90.0 / 88.6 | 45 / 675 | 53 / 722 |
| REST API | 10 / 100 | 34.4 / 17.9 | 34.5 / 18.4 | 10 / 100 | 10 / 100 | 0 / 0 | 0 / 0 |
| REST API | 200 | 1416 | 1640 | 162.4 | 157.9 | 210 | 242 |
| search | 10 / 50 | 34.8 / 25.2 | 36.3 / 28.4 | 10 / 50 | 10 / 50 | 0 / 0 | 0 / 0 |
| search | 100 / 200 | 344 / 6315 | 596 / 6999 | 95.9 / 94.7 | 91.4 / 85.1 | 17 / 667 | 40 / 800 |
| wp-admin | 5 / 10 / 20 | 45.5 / 33.8 / 19.9 | 51.0 / 33.2 / 21.6 | 5 / 10 / 20 | 5 / 10 / 20 | 0 / 0 / 0 | 0 / 0 / 0 |

Resource peaks at 200 rps (home): W-A nginx ~4% / 19 MiB, FPM ~215% / 98 MiB, MySQL ~21% /
468 MiB; W-B Rust ~4% / 28 MiB, FPM ~213% / 109 MiB, MySQL ~22% / 470 MiB. PHP-FPM is the
bottleneck, not the HTTP entry.

**Interpretation**

- Every WordPress request bootstraps WordPress, so there is no Laravel-warm-style speedup.
  At low/medium load p95 is ~25–36 ms and comes almost entirely from PHP/WordPress: FPM reaches
  ~200–215% CPU at 100–200 rps while the HTTP entry stays under ~5%.
- **Static CSS**: Rust and Nginx are effectively identical (p95 ~0.8–1.4 ms at 10–200 rps), so
  the Rust static path does not add measurable overhead.
- **Rust vs Nginx**: at the same offered rate the two stacks are within ~0–20% of each other
  (sometimes W-B faster, sometimes W-A), and they saturate at the same points (home/API at 200
  rps; post/search at 100 rps). W-B is slightly slower/more dropped at the search/post
  saturation edges, which is within the run-to-run noise of a single-host load generator.
  Rust does **not** materially slow WordPress down.
- `wp-admin` was not saturated at 20 rps (p95 ~20–22 ms).
- No page-cache plugin was installed, so these numbers reflect real PHP/DB work.

#### Large stress: 1k–20k offered rps

`./bench/run-wordpress-stress.sh` reuses the same W-A/W-B stacks and thresholds. `static` is
served by the HTTP entry only (Nginx vs Rust); `php` is a trivial `/bench-ping.php` (FastCGI +
PHP, no WordPress boot); `home`/`api` are full WordPress. Sustainable = achieved ≥ 99% of
offered, p95 ≤ 200 ms, errors < 1%.

| scenario | offered/s | W-A achieved/s | W-A p95 | W-B achieved/s | W-B p95 | k6 CPU (A/B) |
|---|---:|---:|---:|---:|---:|---:|
| static CSS | 1k / 5k | 1000 / 5000 | 0.7 / 0.2 ms | 1000 / 5000 | 0.8 / 0.2 ms | 47/51%, 62/65% |
| static CSS | 10k | 9996 | 0.2 ms | 9936 (525 dropped) | **26.0 ms** | 127/126% |
| static CSS | 20k | 4890 (74k dropped) | 552 ms | 7977 (116k dropped) | 768 ms | **297/293%** |
| `/bench-ping.php` | 5k | 5000 | 0.3 ms | 5000 | 0.3 ms | 65/72% |
| WordPress home | 100 | 100 | 27.7 ms | 100 | 24.7 ms | 14/11% |
| WordPress home | 500 / 1k / 5k | 95 / 94 / 100 | 5.7 / 5.5 / 10.1 s | 101 / 101 / 102 | 5.2 / 5.2 / 10.0 s | 34–116% |
| REST API | 100 | 100 | 16.9 ms | 100 | 18.8 ms | 12/14% |
| REST API | 500 / 1k / 5k | 162 / 158 / 158 | 3.2 / 3.3 / 6.5 s | 162 / 157 / 155 | 3.1 / 3.3 / 6.6 s | 44–115% |

Resource peaks (full table in `bench/results/wordpress-stress/summary.md`): static 10k —
Nginx 36.6% CPU / 11.5 MiB vs **Rust 52.8% (its 0.5 CPU cap)** / 21.3 MiB; light PHP 5k —
FPM only ~23–30% CPU; WordPress home 500 — FPM ~209–211% (2 CPU cap), MySQL ~18–20%, entry
<5%; API 500 — FPM at the same cap, MySQL ~20%.

**Interpretation**

- **20k offered is not demonstrated on this host.** k6 is co-located: at 20k it peaked at
  ~293–297% CPU and ~1.2 GiB RSS with 74k/116k dropped iterations, while both entries were also
  at their 0.5 CPU cap. The achieved ~4.9k/8.0k rps is a load-generator + entry limit, not a
  clean 20k server measurement. 10k static is the highest clean point: Nginx sustains ~10k at
  0.2 ms p95 (36.6% CPU), while **Rust hits its 0.5 CPU cap at 10k** (52.8% CPU, 26 ms p95,
  525 dropped) — the only place the Rust entry is measurably worse than Nginx.
- **FastCGI itself is not the limit**: the trivial PHP endpoint sustains 5k rps on both stacks
  (p95 0.3 ms; FPM ~23–30%, entry ~25%). The limit for real WordPress is FPM CPU.
- **WordPress home/API are FPM-bound at ~100 rps** (FPM pinned at ~210% = the 2 CPU cap; MySQL
  only ~17–20%; HTTP entry <7%). Both entries are effectively equal (home p95 27.7 vs 24.7 ms
  at 100; API 16.9 vs 18.8 ms), so there is **no evidence Rust is faster on dynamic WordPress**
  with the same FPM quota. The earlier 200-offered ~96–98 rps observation is reproduced.
- k6 network per 10k static run was ~330 MB received / 14 MB sent; raw `data_received`/
  `data_sent`, CPU/RSS and per-layer peaks are in the result JSON.

```bash
./bench/run-wordpress-stress.sh          # W-A then W-B
./bench/run-wordpress-stress.sh a        # one stack
WP_STRESS_DURATION=12s ./bench/run-wordpress-stress.sh
```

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
shared-cache `onOneServer()` on tasks that should run once. If you keep Laravel
Horizon for its dashboard or auto-balancing, disable queue workers here
(`QUEUE_WORKERS=0` with `QUEUE_POOLS` unset) so only Horizon consumes those queues.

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

**Live deployment:** [**https://laravel-rust-runtime-demo-mcihos.laravel.cloud/**](https://laravel-rust-runtime-demo-mcihos.laravel.cloud/)
([`/healthz`](https://laravel-rust-runtime-demo-mcihos.laravel.cloud/healthz))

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
`APP_DEBUG=false`, a unique `APP_KEY`, `LOG_CHANNEL=stderr`, `QUEUE_CONNECTION=database`,
`CACHE_STORE=database` and `TRUST_FORWARDED_HEADERS=true` (Cloud's edge proxy sets the
client address). The schema check runs before Laravel uses the connection.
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

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
