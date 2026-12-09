#!/usr/bin/env python3
"""End-to-end smoke test for the Laravel + Rust supervisor demo.

Run from the repository root after `docker compose up -d --build`:

    python3 smoke_test.py

It covers: HTML + static asset + JSON echo through Rust -> PHP IPC, a basic job,
a retry-then-succeed job, a failing job written to failed_jobs, a long job that
does not block the web path, the Rust-driven scheduled task, queue worker
respawn after SIGKILL, and bundle reuse after an app restart.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
RESULTS = []


def record(ok, name, detail=""):
    RESULTS.append((ok, name, detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    return ok


def http(path, method="GET", body=None, headers=None, timeout=15):
    data = None
    req_headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)

    request = urllib.request.Request(BASE + path, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()
    except Exception as error:  # connection refused while booting, etc.
        return None, {}, str(error).encode()


def lower_headers(headers):
    return {key.lower(): value for key, value in headers.items()}


def get_json(path, timeout=15):
    status, _, body = http(path, timeout=timeout)
    if status != 200:
        return None
    try:
        return json.loads(body)
    except Exception:
        return None


def wait_for(fn, description, timeout=60.0, interval=0.5):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            value = fn()
            if value:
                return value
            last = value
        except Exception as error:  # noqa: BLE001
            last = error
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description} (last={last!r})")


def status():
    return get_json("/api/status")


def recent_events():
    data = status() or {}
    return data.get("recent", [])


def has_event(name, state, label=None):
    for event in recent_events():
        if event.get("name") != name or event.get("status") != state:
            continue
        if label is not None and event.get("label") != label:
            continue
        return event
    return None


def queue_pids():
    result = subprocess.run(
        ["docker", "compose", "exec", "-T", "app", "pgrep", "-f", "artisan queue:work"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return set()
    return {int(line) for line in result.stdout.split() if line.strip().isdigit()}


def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

    if not record(
        wait_for(lambda: status(), "stack ready (/api/status)", timeout=240),
        "stack becomes ready",
    ):
        return finish()

    health = get_json("/healthz") or {}
    record(bool(health.get("web_worker_connected")), "health: warm PHP web worker connected", health.get("web_worker_connected"))
    record(health.get("release_reused") is False, "first boot extracted a fresh bundle", health.get("release_reused"))
    record(health.get("target_arch") in ("aarch64", "x86_64"), "supervisor reports Linux arch", health.get("target_arch"))

    # 1. Web: HTML page served through Rust -> PHP kernel.
    code, headers, body = http("/")
    text = body.decode("utf-8", "replace")
    record(code == 200, "web: dashboard HTML status 200", code)
    record("Laravel on Rust supervisor" in text, "web: dashboard HTML body through PHP")
    record("text/html" in lower_headers(headers).get("content-type", ""), "web: HTML content-type header")

    # 2. Static asset from the extracted ZIP, served by Rust.
    code, headers, body = http("/assets/demo.css")
    record(code == 200 and b"--accent" in body, "web: packaged CSS asset served", f"{code} {len(body)}B")
    record("text/css" in lower_headers(headers).get("content-type", ""), "web: CSS content-type header")

    # 3. JSON request / status / headers / body through IPC.
    payload = {"hello": "world", "n": 42}
    code, headers, body = http(
        "/api/echo",
        method="POST",
        body=payload,
        headers={"X-Demo-Token": "abc123"},
    )
    echoed = json.loads(body) if code == 200 else {}
    record(code == 200, "web: JSON POST echoed status 200", code)
    record(echoed.get("method") == "POST" and echoed.get("path") == "api/echo", "web: method and path preserved")
    record(echoed.get("json") == payload, "web: JSON body preserved through IPC")
    record(echoed.get("headers", {}).get("x-demo-token") == "abc123", "web: request header preserved")
    record(
        lower_headers(headers).get("x-bridge") == "rust-ipc-to-php-web-worker",
        "web: response header from PHP preserved",
    )

    # 4. Basic job: dispatched by web, executed by the queue worker, written to DB.
    code, _, _ = http("/api/jobs/basic", method="POST", body={"label": "smoke-basic"})
    record(code == 200, "queue: dispatch basic job", code)
    record(
        bool(wait_for(lambda: has_event("RecordJob", "done", "smoke-basic"), "RecordJob done", 30)),
        "queue: basic job processed and written to DB",
    )

    # 5. Retry-then-succeed job.
    http("/api/jobs/retry", method="POST", body={"label": "smoke-retry"})
    done = wait_for(lambda: has_event("FlakyJob", "done", "smoke-retry"), "FlakyJob success after retries", 45)
    retries = [
        event
        for event in recent_events()
        if event.get("name") == "FlakyJob" and event.get("status") == "retrying" and event.get("label") == "smoke-retry"
    ]
    record(int(done.get("attempts", 0)) >= 3, "queue: retry job succeeded on attempt 3", done.get("attempts"))
    record(len(retries) >= 2, "queue: retry job recorded failed attempts", len(retries))

    # 6. Job that exhausts retries and lands in failed_jobs.
    http("/api/jobs/fail", method="POST", body={"label": "smoke-fail"})
    wait_for(lambda: has_event("FailingJob", "failed", "smoke-fail"), "FailingJob recorded in job_events", 30)

    def failed_persisted():
        data = status() or {}
        return data.get("failed_jobs", 0) >= 1 and has_event("FailingJob", "failed", "smoke-fail")

    record(bool(wait_for(failed_persisted, "failed_jobs row", 30)), "queue: failing job written to failed_jobs")

    # 7. Long job must not block the web path (separate PHP processes).
    http("/api/jobs/long", method="POST", body={"seconds": 8})
    page_started = time.time()
    code, _, body = http("/", timeout=5)
    page_elapsed = time.time() - page_started
    record(code == 200 and page_elapsed < 2.0, "concurrency: web served during long job", f"{page_elapsed:.3f}s")
    record(
        bool(wait_for(lambda: has_event("LongJob", "done", "long"), "LongJob done", 30)),
        "queue: long job eventually completes",
    )

    # 8. Rust-driven schedule: native `schedule:run` every wall-clock minute.
    first = wait_for(
        lambda: (status() or {}).get("heartbeat", {}).get("count", 0) >= 1,
        "initial scheduled heartbeat",
        60,
    )
    base = (status() or {})["heartbeat"]["count"]
    record(bool(first), "schedule: boot tick wrote a heartbeat", base)
    wait_for(
        lambda: (status() or {}).get("heartbeat", {}).get("count", 0) > base,
        "next minute heartbeat",
        90,
    )
    updated = (status() or {})["heartbeat"]
    record(updated["count"] > base, "schedule: minute ticker increments heartbeat", f"{base} -> {updated['count']}")
    record(updated.get("last_ran_at") is not None, "schedule: heartbeat timestamp recorded")

    # 9. Kill the queue worker; supervisor must respawn it and keep processing.
    pids = wait_for(lambda: queue_pids() or None, "queue worker before kill", 30)
    victim = sorted(pids)[0]
    subprocess.run(["docker", "compose", "exec", "-T", "app", "kill", "-9", str(victim)], check=True)
    new_pids = wait_for(lambda: (queue_pids() - pids) or None, "queue worker respawn", 30)
    record(bool(new_pids), "resilience: queue worker respawned after SIGKILL", f"{victim} -> {sorted(new_pids)}")
    http("/api/jobs/basic", method="POST", body={"label": "smoke-respawn"})
    record(
        bool(wait_for(lambda: has_event("RecordJob", "done", "smoke-respawn"), "job after respawn", 30)),
        "resilience: queue processes jobs after respawn",
    )

    # 10. Restart the app; the extracted release must be reused, not re-extracted.
    subprocess.run(["docker", "compose", "restart", "app"], check=True, capture_output=True)
    wait_for(lambda: get_json("/healthz") or None, "health after restart", 120)
    health = get_json("/healthz") or {}
    record(health.get("release_reused") is True, "restart: cached bundle reused (no re-extraction)", health.get("release_reused"))
    record(bool(get_json("/api/status")), "restart: app still serving after bundle reuse")

    return finish()


def finish():
    total = len(RESULTS)
    passed = sum(1 for ok, _, _ in RESULTS if ok)
    print()
    print(f"==== {passed}/{total} checks passed ====")
    if passed != total:
        print("failed checks:")
        for ok, name, detail in RESULTS:
            if not ok:
                print(f"  - {name} [{detail}]")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
