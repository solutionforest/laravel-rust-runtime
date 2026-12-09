# Self-hosted CI runner

CI runs on a private, self-hosted GitHub Actions runner. Workflow:
`.github/workflows/ci.yml` targets `runs-on: [self-hosted, linux]`.

## Runner requirements

- Linux host (x86_64 or arm64; the Dockerfile selects the matching static PHP).
- Docker Engine + Compose v2 (`docker compose version` works).
- `python3` (used by `smoke_test.py`).
- At least 4 GB free disk for images/build cache and ~2 GB RAM.
- Network access on first run to pull `mysql:8.4`, `redis:7-alpine`, the
  static PHP artifact, Composer packages and Rust crates.

## Register the runner

Create the runner under the repo (or the org, if it should serve other repos):

```bash
# 1. Get a registration token (repo admin required)
gh api -X POST repos/solutionforest/laravel-rust-runtime/actions/runners/registration-token --jq .token

# 2. On the Linux host
mkdir -p ~/actions-runner && cd ~/actions-runner
curl -fsSL -o runner.tar.gz https://github.com/actions/runner/releases/latest/download/actions-runner-linux-x64.tar.gz
tar xzf runner.tar.gz
./config.sh \
  --url https://github.com/solutionforest/laravel-rust-runtime \
  --token <REGISTRATION_TOKEN> \
  --labels self-hosted,linux \
  --name laravel-rust-runtime-1 \
  --unattended

# 3. Run as a service
sudo ./svc.sh install
sudo ./svc.sh start
sudo ./svc.sh status
```

For an arm64 host use `actions-runner-linux-arm64.tar.gz`.

The workflow matches on `[self-hosted, linux]` by default. If your private
runner has different labels, set a repository variable instead of editing the
workflow:

```bash
gh variable set CI_RUNNER_LABELS \
  --repo solutionforest/laravel-rust-runtime \
  --body '["self-hosted","Linux","X64"]'
```

Docker is used through the host daemon, so the runner user must be in the
`docker` group. The org/repo runner must also be granted access to this private
repository (Actions → Runners → runner group → repository access).

## Security note

Self-hosted runners execute repository code on your machine. Keep this repo
private and avoid enabling this workflow for forks/untrusted PRs. The workflow
already sets `permissions: contents: read` and cleans its Compose volumes
(`docker compose down -v`) before and after every run.
