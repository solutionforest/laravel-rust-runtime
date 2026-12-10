#!/usr/bin/env python3
"""Large WordPress stress: static entry up to 20k offered rps, plus FastCGI /
light PHP / WordPress home / REST API, for W-A (Nginx+FPM) and W-B (Rust+FPM)."""

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import ResourceSampler  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results" / "wordpress-stress"

STACKS = {
    "a": {
        "project": "wpbench-a",
        "compose": ["docker", "compose", "-p", "wpbench-a", "-f", "deploy/wordpress-a/compose.yml"],
        "port": int(os.environ.get("WA_PORT", "18091")),
        "exec_service": "fpm-a",
        "web": "nginx-a",
        "fpm": "fpm-a",
    },
    "b": {
        "project": "wpbench-b",
        "compose": ["docker", "compose", "-p", "wpbench-b", "-f", "deploy/wordpress-b/compose.yml"],
        "port": int(os.environ.get("WB_PORT", "18092")),
        "exec_service": "wordpress-b",
        "web": "wordpress-b",
        "fpm": "fpm-b",
    },
}

SCENARIOS = {
    "static": [1000, 5000, 10000, 20000],
    "php": [100, 500, 1000, 5000],
    "home": [100, 500, 1000, 5000],
    "api": [100, 500, 1000, 5000],
}
WARMUP = {"static": (500, "5s"), "php": (50, "5s"), "home": (50, "5s"), "api": (50, "5s")}
WORDS = "alpha,beta,gamma,delta,epsilon"


def run(cmd, check=True, env=None):
    return subprocess.run(cmd, capture_output=True, text=True, check=check, env=env)


def wait_http(port, path, accepted, timeout=240):
    deadline = time.time() + timeout
    base = f"http://127.0.0.1:{port}"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + path, timeout=5) as response:
                if response.status in accepted:
                    return response.status
        except urllib.error.HTTPError as error:
            if error.code in accepted:
                return error.code
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)
    raise RuntimeError(f"timed out waiting for {base}{path}")


def compose_exec(stack, *args, **kwargs):
    return run(stack["compose"] + ["exec", "-T", stack["exec_service"], *args], **kwargs)


def setup_stack(stack):
    run(stack["compose"] + ["down", "-v", "--remove-orphans"], check=False)
    run(stack["compose"] + ["up", "-d", "--build"])
    wait_http(stack["port"], "/wp-admin/install.php", {200, 302})
    if stack["project"] == "wpbench-b":
        wait_http(stack["port"], "/healthz", {200})
    seeded = compose_exec(stack, "bash", "/usr/local/bin/install-seed.sh", check=False)
    if seeded.returncode != 0:
        raise RuntimeError(f"seed failed: {seeded.stdout}\n{seeded.stderr}")
    result = compose_exec(
        stack, "wp", "eval", "echo wp_make_link_relative(get_stylesheet_uri());", "--allow-root"
    )
    static = result.stdout.strip() or "/wp-includes/css/dashicons.min.css"
    wait_http(stack["port"], static, {200})
    wait_http(stack["port"], "/bench-ping.php", {200})
    return static


def metric(summary, name):
    return summary.get("metrics", {}).get(name, {}).get("values", {})


def trend(summary, name):
    values = metric(summary, name)
    return {
        "p50": values.get("p(50)"),
        "p95": values.get("p(95)"),
        "p99": values.get("p(99)"),
        "avg": values.get("avg"),
        "count": values.get("count"),
    }


def compact(summary):
    return {
        "http_req_duration": trend(summary, "http_req_duration"),
        "http_reqs": metric(summary, "http_reqs"),
        "http_req_failed_rate": metric(summary, "http_req_failed").get("rate"),
        "dropped_iterations": metric(summary, "dropped_iterations").get("count") or 0,
        "iterations": metric(summary, "iterations").get("count") or 0,
        "timeouts": metric(summary, "wp_timeouts").get("count") or 0,
        "data_received": metric(summary, "data_received").get("count") or 0,
        "data_sent": metric(summary, "data_sent").get("count") or 0,
    }


class K6Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop_event = threading.Event()
        self.pid = None
        self.max_cpu = 0.0
        self.max_rss_mib = 0.0

    def run(self):
        while not self.stop_event.is_set():
            if self.pid:
                result = subprocess.run(
                    ["ps", "-o", "%cpu=,rss=", "-p", str(self.pid)],
                    capture_output=True, text=True,
                )
                parts = result.stdout.split()
                if len(parts) >= 2:
                    try:
                        self.max_cpu = max(self.max_cpu, float(parts[0]))
                        self.max_rss_mib = max(self.max_rss_mib, float(parts[1]) / 1024.0)
                    except ValueError:
                        pass
            self.stop_event.wait(0.5)

    def stop(self):
        self.stop_event.set()
        self.join(timeout=5)
        return {"max_cpu_percent": round(self.max_cpu, 1), "max_rss_mib": round(self.max_rss_mib, 1)}


def run_k6(stack, scenario, rate, duration, static, summary_path, log_path):
    env = os.environ.copy()
    env.update(
        {
            "BASE_URL": f"http://127.0.0.1:{stack['port']}",
            "SCENARIO": scenario,
            "RATE": str(rate),
            "DURATION": duration,
            "STATIC_PATH": static,
            "WORDS": WORDS,
            "SUMMARY_PATH": str(summary_path),
        }
    )

    sampler = K6Sampler()
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            ["k6", "run", str(ROOT / "bench" / "k6" / "wordpress.js")],
            env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
        )
        sampler.pid = proc.pid
        sampler.start()
        code = proc.wait()
        k6_stats = sampler.stop()

    if code != 0:
        raise RuntimeError(f"k6 exited {code}; see {log_path}")
    with open(summary_path, encoding="utf-8") as handle:
        return json.load(handle), k6_stats


def peak(resources, needle):
    for name, values in (resources or {}).items():
        if needle in name:
            return values
    return {}


def run_stack(key, args):
    stack = STACKS[key]
    out = RESULTS / key
    out.mkdir(parents=True, exist_ok=True)
    print(f"[wp-stress] === {key}: {stack['project']} ===")
    static = setup_stack(stack)
    print(f"[wp-stress] {key}: static {static}")

    for scenario, rates in SCENARIOS.items():
        scenario_dir = out / scenario
        raw = scenario_dir / "raw"
        raw.mkdir(parents=True, exist_ok=True)

        warmup_rate, warmup_duration = WARMUP[scenario]
        run_k6(stack, scenario, warmup_rate, warmup_duration, static, raw / "warmup.json", raw / "warmup.log")

        for rate in rates:
            label = f"{rate:g}"
            containers = ResourceSampler(stack["project"])
            containers.start()
            summary, k6_stats = run_k6(
                stack, scenario, rate, args.duration, static,
                raw / f"k6-{label}.json", raw / f"k6-{label}.log",
            )
            resources = containers.stop()
            row = {
                "stack": key,
                "scenario": scenario,
                "rate": rate,
                "duration": args.duration,
                "static_path": static,
                "k6": compact(summary),
                "resources": {
                    "web": peak(resources, stack["web"]),
                    "fpm": peak(resources, stack["fpm"]),
                    "mysql": peak(resources, "mysql"),
                },
                "k6_host": k6_stats,
            }
            with open(scenario_dir / f"run-{label}.json", "w", encoding="utf-8") as handle:
                json.dump(row, handle, indent=2)
            k6 = row["k6"]
            success = (k6["http_reqs"].get("rate") or 0) * (1 - (k6.get("http_req_failed_rate") or 0))
            print(
                f"[wp-stress] {key} {scenario} offered {label}/s: "
                f"success~{success:.0f}/s p95={(k6['http_req_duration'].get('p95') or 0):.1f}ms "
                f"drop={k6['dropped_iterations']} k6cpu={k6_stats['max_cpu_percent']}%"
            )

    with open(out / "meta.json", "w", encoding="utf-8") as handle:
        json.dump(
            {"stack": key, "project": stack["project"], "port": stack["port"], "static_path": static},
            handle, indent=2,
        )

    if not args.keep:
        run(stack["compose"] + ["down", "-v", "--remove-orphans"], check=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stacks", nargs="*", default=["a", "b"])
    parser.add_argument("--duration", default="12s")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    for key in args.stacks:
        run_stack(key, args)


if __name__ == "__main__":
    main()
