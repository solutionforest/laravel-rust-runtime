# CI Runners

CI in `.github/workflows/ci.yml` runs on **GitHub-hosted `ubuntu-latest` runners**
for this public repository, covering:

- Rust unit tests (`cargo test --locked`) and worker-only supervisor tests (`worker_only_test.py`)
- Embedded Laravel Cloud single-binary build (`packaging/build-cloud.sh`)
- Laravel Docker smoke + warm-worker isolation in `basic` and `octane` modes (`./smoke-test.sh --down`)
- WordPress FastCGI Docker smoke (`./deploy/wordpress/smoke.sh --down`)

## Optional: running on a self-hosted runner in a private fork

If you fork this repository privately and want to use a self-hosted Linux runner
instead of GitHub-hosted minutes, replace `runs-on: ubuntu-latest` in
`.github/workflows/ci.yml` with your runner labels (for example
`runs-on: [self-hosted, linux]`).

### Runner requirements

- Linux host (`x86_64` or `arm64`; the Dockerfiles select the matching static PHP).
- Docker Engine + Compose v2 (`docker compose version` works).
- Rust toolchain (`cargo`), `python3`.
- At least 4 GB free disk for images/build cache and ~2 GB RAM.
- Network access on first run to pull `mysql:8.4`, `redis:7-alpine`,
  `wordpress:6.8.3-php8.3-fpm`, the static PHP artifact, Composer packages, and Rust crates.

### Security note

Self-hosted runners execute repository code directly on the host machine. Never
point a public repository's `pull_request` workflow at a self-hosted runner.
