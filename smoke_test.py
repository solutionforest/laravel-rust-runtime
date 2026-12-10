#!/usr/bin/env python3
"""End-to-end smoke test for the Laravel + Rust supervisor demo.

Run from the repository root after `docker compose up -d --build`:

    python3 smoke_test.py

It covers: HTML + static asset + JSON echo through Rust -> PHP IPC, a basic job,
a retry-then-succeed job, a failing job written to failed_jobs, a long job that
does not block the web path, the Rust-driven scheduled task, queue worker
respawn after SIGKILL, and bundle reuse after an app restart. It also runs the
warm-worker isolation suite (cookies/sessions, form + multipart upload, locale and
auth reset, multiple Set-Cookie, forwarded client IP/scheme) and checks worker
recycling with WEB_MAX_REQUESTS=5.
"""

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
RESULTS = []


def record(ok, name, detail=""):
    RESULTS.append((ok, name, detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    return ok


def http(path, method="GET", body=None, headers=None, timeout=15):
    data = None
    req_headers = {
        "Accept": "application/json",
        "User-Agent": "Laravel-Rust-Runtime-Smoke/1.0",
    }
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


class Client:
    """Minimal HTTP client with its own cookie jar (one per simulated user)."""

    def __init__(self, base=None):
        self.base = base or BASE
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, path, method="GET", body=None, headers=None, timeout=25):
        data = None
        req_headers = {
            "Accept": "application/json",
            "User-Agent": "Laravel-Rust-Runtime-Smoke/1.0",
        }
        if isinstance(body, dict):
            data = json.dumps(body).encode()
            req_headers["Content-Type"] = "application/json"
        elif isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        if headers:
            req_headers.update(headers)

        request = urllib.request.Request(self.base + path, data=data, headers=req_headers, method=method)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()
        except Exception as error:  # noqa: BLE001
            return None, {}, str(error).encode()

    def json(self, path, **kwargs):
        status, _, body = self.request(path, **kwargs)
        try:
            return status, (json.loads(body) if body else {})
        except Exception:  # noqa: BLE001
            return status, {}


def multipart_body(fields, files):
    boundary = "----laravelrust" + str(int(time.time() * 1000))
    chunks = []
    for name, value in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    for name, (filename, content, mime) in files.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
            f'Content-Type: {mime}\r\n\r\n'.encode()
        )
        chunks.append(content + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return boundary, b"".join(chunks)


def compose_logs(service="app"):
    result = subprocess.run(
        ["docker", "compose", "logs", "--no-color", service],
        capture_output=True,
        text=True,
    )
    return result.stdout


def jpeg_dimensions(data):
    """Return (width, height) parsed from JPEG SOF markers, or None."""
    if not data.startswith(b"\xff\xd8"):
        return None
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            index += 2
            continue
        length = int.from_bytes(data[index + 2:index + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height = int.from_bytes(data[index + 5:index + 7], "big")
            width = int.from_bytes(data[index + 7:index + 9], "big")
            return (width, height)
        index += 2 + length
    return None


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

    # 8. Resize image demo: fixed JPEG samples resized by the Redis queue worker.
    samples = [
        "landscape-1600x1200.jpg",
        "portrait-1200x1600.jpg",
        "wide-1920x1080.jpg",
        "square-1000x1000.jpg",
    ]
    accepted = []
    for sample in samples:
        code, _, body = http("/api/jobs/resize", method="POST", body={"sample": sample}, timeout=15)
        payload = json.loads(body) if code == 202 else {}
        record(code == 202, f"resize: dispatch {sample} returns 202", code)
        record(bool(payload.get("job_id")), f"resize: {sample} returns a job id", payload.get("job_id"))
        if payload.get("job_id"):
            accepted.append(payload["job_id"])

    final = {}
    pending = set(accepted)
    deadline = time.time() + 120
    while pending and time.time() < deadline:
        for job_id in list(pending):
            code, _, body = http("/api/jobs/" + job_id, timeout=10)
            if code == 200:
                job = json.loads(body)
                if job.get("status") in ("done", "failed"):
                    final[job_id] = job
                    pending.discard(job_id)
        if pending:
            time.sleep(0.4)

    record(not pending, "resize: every accepted job reached a terminal state", f"{len(final)}/{len(accepted)}")

    for job_id in accepted:
        job = final.get(job_id) or (get_json("/api/jobs/" + job_id) or {})
        label = job.get("sample", job_id)
        record(job.get("status") == "done", f"resize: {label} final status done", job.get("status"))

        source_w = job.get("source_width") or 0
        source_h = job.get("source_height") or 0
        thumb_w = job.get("thumb_width") or 0
        thumb_h = job.get("thumb_height") or 0
        dims_ok = (
            thumb_w > 0
            and thumb_h > 0
            and max(thumb_w, thumb_h) <= 320
            and source_w > 0
            and source_h > 0
            and abs((thumb_w / thumb_h) - (source_w / source_h)) <= 0.01 * (source_w / source_h)
        )
        record(bool(dims_ok), f"resize: {label} thumbnail size/aspect ratio", f"{thumb_w}x{thumb_h} from {source_w}x{source_h}")

        code, headers, body = http("/api/jobs/" + job_id + "/thumbnail", timeout=15)
        actual = jpeg_dimensions(body) if code == 200 else None
        record(
            code == 200 and lower_headers(headers).get("content-type", "").startswith("image/jpeg"),
            f"resize: {label} thumbnail download is image/jpeg",
            code,
        )
        record(body[:2] == b"\xff\xd8", f"resize: {label} thumbnail is a real JPEG", body[:2].hex())
        record(actual == (thumb_w, thumb_h), f"resize: {label} decoded JPEG dimensions match DB", f"{actual} vs {(thumb_w, thumb_h)}")

    export = get_json("/api/resize/export") or {}
    exported_ids = {job.get("job_id") for job in export.get("jobs", [])}
    record(set(accepted).issubset(exported_ids), "resize: export lists every accepted job", f"{len(exported_ids)} rows")

    # 9. Rust-driven schedule: native `schedule:run` every wall-clock minute.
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

    # 10. Kill the queue worker; supervisor must respawn it and keep processing.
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

    # 11. Restart the app; the extracted release must be reused, not re-extracted.
    subprocess.run(["docker", "compose", "restart", "app"], check=True, capture_output=True)
    wait_for(lambda: get_json("/healthz") or None, "health after restart", 120)
    health = get_json("/healthz") or {}
    record(health.get("release_reused") is True, "restart: cached bundle reused (no re-extraction)", health.get("release_reused"))
    record(bool(get_json("/api/status")), "restart: app still serving after bundle reuse")

    # 12. Request isolation on one warm worker (WEB_WORKERS=1 in docker-compose).
    client_a = Client()
    client_b = Client()
    guest = Client()
    guest_after_boom = Client()

    st, _ = client_a.json("/test/login/alice", method="POST")
    st, me = client_a.json("/test/me")
    record(st == 200 and me.get("user") == "alice@example.test", "isolation: A login then /test/me is A", me)

    client_b.json("/test/login/bob", method="POST")
    st, me = client_b.json("/test/me")
    record(st == 200 and me.get("user") == "bob@example.test", "isolation: B login then /test/me is B", me)

    st, me = guest.json("/test/me")
    record(st == 200 and me.get("guest") is True, "isolation: no cookie is guest", me)

    st, me = client_a.json("/test/me")
    record(st == 200 and me.get("user") == "alice@example.test", "isolation: A session survives B and guest requests", me)

    st, loc = client_a.json("/test/locale")
    default_locale = loc.get("locale")
    client_a.json("/test/locale/fr", method="POST")
    st, loc = client_a.json("/test/locale")
    record(
        st == 200 and loc.get("locale") == default_locale,
        "isolation: locale reset on the next request",
        f"default={default_locale} got={loc.get('locale')}",
    )

    st, _, _ = guest_after_boom.request("/test/boom")
    record(st == 500, "isolation: /test/boom returns 500", st)
    st, me = guest_after_boom.json("/test/me")
    record(st == 200 and me.get("guest") is True, "isolation: request after exception is clean guest", me)

    upload_bytes = b"laravel-rust-isolation-upload-\x00\x01\x02"
    boundary, body_bytes = multipart_body(
        {"note": "hello"},
        {"file": ("sample.bin", upload_bytes, "application/octet-stream")},
    )
    st, _, resp = client_a.request(
        "/test/upload",
        method="POST",
        body=body_bytes,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    payload = json.loads(resp) if st == 200 and resp else {}
    record(
        st == 200
        and payload.get("name") == "sample.bin"
        and payload.get("size") == len(upload_bytes)
        and payload.get("sha256") == hashlib.sha256(upload_bytes).hexdigest(),
        "isolation: multipart upload name/size/sha256",
        payload,
    )

    st, _, resp = client_a.request(
        "/test/form",
        method="POST",
        body=b"alpha=one&beta=two+words&nested%5Bx%5D=3",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    form = json.loads(resp) if st == 200 and resp else {}
    input_data = form.get("input", {})
    record(
        st == 200
        and input_data.get("alpha") == "one"
        and input_data.get("beta") == "two words"
        and (input_data.get("nested") or {}).get("x") == "3",
        "isolation: urlencoded form values",
        input_data,
    )

    st, headers, _ = client_a.request("/test/cookies")
    set_cookies = headers.get_all("Set-Cookie") if hasattr(headers, "get_all") else None
    set_cookies = set_cookies or []
    record(
        st == 200
        and any("isolation_a" in value for value in set_cookies)
        and any("isolation_b" in value for value in set_cookies),
        "isolation: multiple Set-Cookie preserved",
        set_cookies,
    )

    st, info = client_a.json(
        "/test/request",
        headers={"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"},
    )
    record(
        st == 200 and info.get("ip") == "203.0.113.9" and info.get("secure") is True,
        "bridge: client IP and scheme forwarded",
        info,
    )

    # 13. WEB_MAX_REQUESTS recycling: one worker serves 5 then the supervisor
    # replaces it; no request should see a 502.
    env = os.environ.copy()
    env["WEB_MAX_REQUESTS"] = "5"
    subprocess.run(
        ["docker", "compose", "up", "-d", "--force-recreate", "--no-deps", "app"],
        env=env,
        check=True,
        capture_output=True,
    )
    wait_for(
        lambda: (get_json("/healthz") or {}).get("web_worker_connected") is True,
        "app healthy after WEB_MAX_REQUESTS=5",
        120,
    )
    baseline = compose_logs().count("web-1: started pid")
    codes = []
    for _ in range(20):
        code, _, _ = http("/api/echo", method="POST", body={"ping": "pong"})
        codes.append(code)
    record(all(code == 200 for code in codes), "recycle: 20 requests all 200 with WEB_MAX_REQUESTS=5", codes)
    after = compose_logs().count("web-1: started pid")
    record(after - baseline >= 3, "recycle: supervisor replaced the warm worker", f"{baseline} -> {after}")
    record(bool(get_json("/api/status")), "recycle: stack still serving after worker replacement")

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
