#!/usr/bin/env python3
"""Drive the WordPress W-A (Nginx+FPM) vs W-B (Rust+FastCGI+FPM) benchmark."""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import ResourceSampler  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results" / "wordpress"

STACKS = {
    "a": {
        "project": "wpbench-a",
        "compose": ["docker", "compose", "-p", "wpbench-a", "-f", "deploy/wordpress-a/compose.yml"],
        "port": int(os.environ.get("WA_PORT", "18091")),
        "exec_service": "fpm-a",
        "web_prefix": "nginx-a",
        "fpm_prefix": "fpm-a",
    },
    "b": {
        "project": "wpbench-b",
        "compose": ["docker", "compose", "-p", "wpbench-b", "-f", "deploy/wordpress-b/compose.yml"],
        "port": int(os.environ.get("WB_PORT", "18092")),
        "exec_service": "wordpress-b",
        "web_prefix": "wordpress-b",
        "fpm_prefix": "fpm-b",
    },
}

SCENARIOS = ["static", "home", "post", "api", "search", "admin"]
DEFAULT_RATES = [10, 50, 100, 200]
DEFAULT_ADMIN_RATES = [5, 10, 20]
WORDS = "alpha,beta,gamma,delta,epsilon"


def run(cmd, check=True, env=None):
    return subprocess.run(cmd, capture_output=True, text=True, check=check, env=env)


def wait_http(port, path, accepted, timeout=180):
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


def seed(stack):
    result = compose_exec(stack, "bash", "/usr/local/bin/install-seed.sh", check=False)
    if result.returncode != 0:
        raise RuntimeError(f"seed failed: {result.stdout}\n{result.stderr}")
    print(f"[wp-bench] seeded {stack['project']}: {result.stdout.strip()}")


def static_path(stack):
    result = compose_exec(
        stack, "wp", "eval", "echo wp_make_link_relative(get_stylesheet_uri());", "--allow-root"
    )
    path = result.stdout.strip()
    return path or "/wp-includes/css/dashicons.min.css"


def capture_env(stack, out):
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        f"project={stack['project']} port={stack['port']}",
        "== php ==",
        compose_exec(stack, "php", "-v").stdout.strip(),
        compose_exec(stack, "php", "-r", 'print_r(gd_info());').stdout.strip(),
        "== opcache ==",
        compose_exec(stack, "sh", "-c", "php -i | grep -i opcache").stdout,
        "== modules ==",
        compose_exec(stack, "php", "-m").stdout,
        "== containers ==",
        run(stack["compose"] + ["ps", "--format", "{{.Name}} {{.Status}}"]).stdout,
    ]
    (out / "env.txt").write_text("\n".join(lines), encoding="utf-8")


def metric_values(summary, name):
    return summary.get("metrics", {}).get(name, {}).get("values", {})


def trend(summary, name):
    values = metric_values(summary, name)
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
        "http_reqs": metric_values(summary, "http_reqs"),
        "http_req_failed_rate": metric_values(summary, "http_req_failed").get("rate"),
        "dropped_iterations": metric_values(summary, "dropped_iterations").get("count") or 0,
        "iterations": metric_values(summary, "iterations").get("count") or 0,
    }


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
            "WP_USER": "admin",
            "WP_PASS": "AdminPass123!",
        }
    )
    with open(log_path, "w", encoding="utf-8") as log:
        subprocess.run(
            ["k6", "run", str(ROOT / "bench" / "k6" / "wordpress.js")],
            env=env,
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
    with open(summary_path, encoding="utf-8") as handle:
        return json.load(handle)


def resource_peaks(resources, stack):
    web = fpm = mysql = {}
    for name, values in (resources or {}).items():
        if stack["web_prefix"] in name:
            web = values
        elif stack["fpm_prefix"] in name:
            fpm = values
        elif "mysql" in name:
            mysql = values
    return {"web": web, "fpm": fpm, "mysql": mysql}


def run_stack(key, args):
    stack = STACKS[key]
    out = RESULTS / key
    out.mkdir(parents=True, exist_ok=True)
    print(f"[wp-bench] === {key}: {stack['project']} ===")

    run(stack["compose"] + ["down", "-v", "--remove-orphans"], check=False)
    run(stack["compose"] + ["up", "-d", "--build"])
    wait_http(stack["port"], "/wp-admin/install.php", {200, 302})
    if key == "b":
        wait_http(stack["port"], "/healthz", {200})
    seed(stack)
    static = static_path(stack)
    capture_env(stack, out)
    print(f"[wp-bench] {key}: static path {static}")

    rates = args.rates if key in ("a", "b") else DEFAULT_RATES
    admin_rates = args.admin_rates
    summary_rows = []

    for scenario in SCENARIOS:
        scenario_rates = admin_rates if scenario == "admin" else rates
        scenario_dir = out / scenario
        raw = scenario_dir / "raw"
        raw.mkdir(parents=True, exist_ok=True)

        # Warm-up (discarded).
        run_k6(stack, scenario, 5, "6s", static, raw / "warmup.json", raw / "warmup.log")

        for rate in scenario_rates:
            label = f"{rate:g}"
            sampler = ResourceSampler(stack["project"])
            sampler.start()
            summary = run_k6(
                stack, scenario, rate, args.duration, static,
                raw / f"k6-{label}.json", raw / f"k6-{label}.log",
            )
            resources = sampler.stop()
            row = {
                "stack": key,
                "scenario": scenario,
                "rate": rate,
                "duration": args.duration,
                "static_path": static,
                "k6": compact(summary),
                "resources": resource_peaks(resources, stack),
            }
            with open(scenario_dir / f"run-{label}.json", "w", encoding="utf-8") as handle:
                json.dump(row, handle, indent=2)
            summary_rows.append(row)
            print(
                f"[wp-bench] {key} {scenario} @ {label}/s "
                f"p95={(row['k6']['http_req_duration'].get('p95') or 0):.1f}ms "
                f"drop={row['k6']['dropped_iterations']}"
            )

    with open(out / "meta.json", "w", encoding="utf-8") as handle:
        json.dump(
            {
                "stack": key,
                "project": stack["project"],
                "port": stack["port"],
                "static_path": static,
                "php": compose_exec(stack, "php", "-v").stdout.strip().splitlines()[0],
            },
            handle,
            indent=2,
        )

    if not args.keep:
        run(stack["compose"] + ["down", "-v", "--remove-orphans"], check=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stacks", nargs="*", default=["a", "b"])
    parser.add_argument("--rates", type=lambda value: [float(x) for x in value.split(",")], default=DEFAULT_RATES)
    parser.add_argument("--admin-rates", type=lambda value: [float(x) for x in value.split(",")], default=DEFAULT_ADMIN_RATES)
    parser.add_argument("--duration", default="12s")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    for key in args.stacks:
        run_stack(key, args)


if __name__ == "__main__":
    main()
