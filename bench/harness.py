#!/usr/bin/env python3
"""Drive the k6 A/B benchmark for one stack and capture raw + aggregated results.

For each fixed arrival rate it runs k6, snapshots the server-side backlog, waits
for the queue to drain, then exports the resize_jobs rows so queue wait, resize
time and dispatch-to-completion latency can be computed from server timestamps.
"""

import argparse
import json
import os
import re
import statistics
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def http(base, path, method="GET", body=None, timeout=30):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except Exception:  # noqa: BLE001
        return None, b""


def get_json(base, path, timeout=30):
    status, body = http(base, path, timeout=timeout)
    if status != 200:
        return None
    try:
        return json.loads(body)
    except Exception:  # noqa: BLE001
        return None


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    rank = (p / 100.0) * (len(ordered) - 1)
    low = int(rank)
    high = min(len(ordered) - 1, low + 1)
    if low == high:
        return float(ordered[low])
    fraction = rank - low
    return ordered[low] * (1 - fraction) + ordered[high] * fraction


def pct_block(values):
    present = [value for value in values if value is not None]
    if not present:
        return {"count": 0}
    return {
        "count": len(present),
        "p50": round(percentile(present, 50), 2),
        "p95": round(percentile(present, 95), 2),
        "p99": round(percentile(present, 99), 2),
        "avg": round(statistics.mean(present), 2),
        "max": round(max(present), 2),
    }


def wait_ready(base, timeout=240):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if get_json(base, "/api/status", timeout=5):
            return True
        time.sleep(1)
    raise RuntimeError("stack did not become ready")


def resize_backlog(base):
    status = get_json(base, "/api/status", timeout=10) or {}
    resize = status.get("resize", {})
    return int(resize.get("queued", 0)) + int(resize.get("processing", 0))


def drain(base, timeout):
    started = time.time()
    deadline = started + timeout
    while time.time() < deadline:
        if resize_backlog(base) == 0:
            return 0, round(time.time() - started, 2)
        time.sleep(0.5)
    return resize_backlog(base), round(time.time() - started, 2)


def run_k6(script, base, rate, duration, summary_path, log_path):
    env = os.environ.copy()
    env.update(
        {
            "BASE_URL": base,
            "RATE": str(rate),
            "DURATION": duration,
            "SUMMARY_PATH": str(summary_path),
        }
    )
    with open(log_path, "w", encoding="utf-8") as log:
        subprocess.run(
            ["k6", "run", str(ROOT / "bench" / "k6" / script)],
            env=env,
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
    with open(summary_path, encoding="utf-8") as handle:
        return json.load(handle)


def metric_values(summary, name):
    return summary.get("metrics", {}).get(name, {})


def trend(summary, name):
    values = metric_values(summary, name).get("values", {})
    return {
        "p50": values.get("p(50)"),
        "p95": values.get("p(95)"),
        "p99": values.get("p(99)"),
        "avg": values.get("avg"),
        "count": values.get("count"),
    }


def counter(summary, name):
    return metric_values(summary, name).get("values", {}).get("count")


def compact_k6(summary):
    return {
        "http_req_duration": trend(summary, "http_req_duration"),
        "http_reqs": {
            "count": counter(summary, "http_reqs"),
            "rate": metric_values(summary, "http_reqs").get("values", {}).get("rate"),
        },
        "http_req_failed_rate": metric_values(summary, "http_req_failed").get("values", {}).get("rate"),
        "dropped_iterations": counter(summary, "dropped_iterations") or 0,
        "iterations": counter(summary, "iterations") or 0,
        "resize_accepted": counter(summary, "resize_accepted"),
        "resize_rejected": counter(summary, "resize_rejected"),
        "resize_dispatch_ms": trend(summary, "resize_dispatch_ms"),
    }


def parse_percent(value):
    try:
        return float(value.replace("%", "").strip())
    except Exception:  # noqa: BLE001
        return 0.0


def parse_mib(value):
    match = re.match(r"([\d.]+)\s*([KMG])iB", value.strip())
    if not match:
        return 0.0
    number = float(match.group(1))
    unit = match.group(2)
    factor = {"K": 1 / 1024, "M": 1, "G": 1024}[unit]
    return round(number * factor, 1)


class ResourceSampler(threading.Thread):
    def __init__(self, prefix):
        super().__init__(daemon=True)
        self.prefix = prefix
        self.stop_event = threading.Event()
        self.samples = {}  # container -> {"cpu": [...], "mem": [...]}

    def run(self):
        while not self.stop_event.is_set():
            try:
                names = subprocess.run(
                    ["docker", "ps", "--filter", f"name={self.prefix}", "--format", "{{.Names}}"],
                    capture_output=True,
                    text=True,
                ).stdout.split()
                if names:
                    stats = subprocess.run(
                        ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}", *names],
                        capture_output=True,
                        text=True,
                    ).stdout
                    for line in stats.splitlines():
                        parts = line.split("\t")
                        if len(parts) < 3:
                            continue
                        name, cpu, mem = parts[0], parts[1], parts[2]
                        entry = self.samples.setdefault(name, {"cpu": [], "mem": []})
                        entry["cpu"].append(parse_percent(cpu))
                        entry["mem"].append(parse_mib(mem.split("/")[0]))
            except Exception:  # noqa: BLE001
                pass
            self.stop_event.wait(1.5)

    def stop(self):
        self.stop_event.set()
        self.join(timeout=5)
        return {
            name: {
                "max_cpu_percent": round(max(values["cpu"]), 1) if values["cpu"] else None,
                "max_mem_mib": max(values["mem"]) if values["mem"] else None,
            }
            for name, values in self.samples.items()
        }


def server_metrics(export):
    jobs = export.get("jobs", [])
    done = [job for job in jobs if job.get("status") == "done"]
    failed = [job for job in jobs if job.get("status") == "failed"]
    queue_wait = [job.get("queue_wait_ms") for job in done]
    resize_ms = [job.get("resize_ms") for job in done]
    total_ms = [job.get("total_ms") for job in done]

    window_seconds = 0.0
    if done:
        first = min(job["received_ms"] for job in jobs if job.get("received_ms") is not None)
        last = max(job["finished_ms"] for job in done if job.get("finished_ms") is not None)
        window_seconds = max(0.0, (last - first) / 1000.0)

    completed = len(done)
    return {
        "jobs_seen_by_server": len(jobs),
        "done": completed,
        "failed": len(failed),
        "incomplete": len(jobs) - completed - len(failed),
        "failure_rate": round(len(failed) / max(1, completed + len(failed)), 4),
        "completed_per_second": round(completed / window_seconds, 2) if window_seconds > 0 else 0.0,
        "completion_window_seconds": round(window_seconds, 2),
        "queue_wait_ms": pct_block(queue_wait),
        "resize_ms": pct_block(resize_ms),
        "total_ms": pct_block(total_ms),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stack", required=True, choices=["a", "b"])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--control-rates", default="25,100,300")
    parser.add_argument("--resize-rates", default="4,20,60,120")
    parser.add_argument("--control-duration", default="15s")
    parser.add_argument("--resize-duration", default="20s")
    parser.add_argument("--drain-timeout", type=int, default=120)
    parser.add_argument("--stats-prefix", default="")
    parser.add_argument("--skip-warmup", action="store_true")
    args = parser.parse_args()

    out = Path(args.out)
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    base = args.base_url.rstrip("/")

    control_rates = [float(x) for x in args.control_rates.split(",") if x.strip()]
    resize_rates = [float(x) for x in args.resize_rates.split(",") if x.strip()]

    started_at = now_iso()
    wait_ready(base)
    print(f"[harness] stack {args.stack} ready at {base}")

    if not args.skip_warmup:
        print("[harness] warm-up")
        run_k6("control.js", base, 10, "10s", raw / "warmup-control.json", raw / "warmup-control.log")
        run_k6("resize.js", base, 2, "10s", raw / "warmup-resize.json", raw / "warmup-resize.log")
        drain(base, args.drain_timeout)

    for rate in control_rates:
        label = f"{rate:g}"
        print(f"[harness] control @ {label}/s for {args.control_duration}")
        summary = run_k6(
            "control.js", base, rate, args.control_duration,
            raw / f"k6-control-{label}.json", raw / f"k6-control-{label}.log",
        )
        with open(out / f"run-control-{label}.json", "w", encoding="utf-8") as handle:
            json.dump(
                {"kind": "control", "rate": rate, "duration": args.control_duration, "k6": compact_k6(summary)},
                handle, indent=2,
            )

    for rate in resize_rates:
        label = f"{rate:g}"
        drain(base, args.drain_timeout)
        since = now_iso()
        print(f"[harness] resize @ {label}/s for {args.resize_duration} (since {since})")

        sampler = ResourceSampler(args.stats_prefix) if args.stats_prefix else None
        if sampler:
            sampler.start()

        summary = run_k6(
            "resize.js", base, rate, args.resize_duration,
            raw / f"k6-resize-{label}.json", raw / f"k6-resize-{label}.log",
        )

        resources = sampler.stop() if sampler else {}
        backlog_at_end = resize_backlog(base)
        remaining, drain_seconds = drain(base, args.drain_timeout)
        export = get_json(base, f"/api/resize/export?since={since}", timeout=60) or {"jobs": []}

        with open(raw / f"resize-{label}.export.json", "w", encoding="utf-8") as handle:
            json.dump(export, handle)

        run = {
            "kind": "resize",
            "rate": rate,
            "duration": args.resize_duration,
            "since": since,
            "backlog_at_load_end": backlog_at_end,
            "drain_seconds": drain_seconds,
            "remaining_after_drain": remaining,
            "resources": resources,
            "k6": compact_k6(summary),
            "server": server_metrics(export),
        }
        with open(out / f"run-resize-{label}.json", "w", encoding="utf-8") as handle:
            json.dump(run, handle, indent=2)

    k6_version = subprocess.run(["k6", "version"], capture_output=True, text=True).stdout.strip()
    with open(out / "run-meta.json", "w", encoding="utf-8") as handle:
        json.dump(
            {
                "stack": args.stack,
                "base_url": base,
                "started_at": started_at,
                "finished_at": now_iso(),
                "k6": k6_version,
                "control_rates": control_rates,
                "resize_rates": resize_rates,
                "control_duration": args.control_duration,
                "resize_duration": args.resize_duration,
                "drain_timeout_seconds": args.drain_timeout,
            },
            handle, indent=2,
        )
    print(f"[harness] stack {args.stack} done -> {out}")


if __name__ == "__main__":
    main()
