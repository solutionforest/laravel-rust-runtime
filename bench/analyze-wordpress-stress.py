#!/usr/bin/env python3
"""Combine W-A/W-B WordPress stress results, sustainable RPS and bottlenecks."""

import argparse
import json
from pathlib import Path

STACKS = [("a", "W-A Nginx+FPM"), ("b", "W-B Rust+FPM")]
SCENARIOS = ["static", "php", "home", "api"]
STACK_IDS = [stack for stack, _ in STACKS]
LABEL = dict(STACKS)
THRESHOLD_P95_MS = 200.0
THRESHOLD_ERROR = 0.01
THRESHOLD_SUCCESS_RATIO = 0.99


def load(results, stack):
    out = {}
    directory = results / stack
    if not directory.is_dir():
        return out
    for path in sorted(directory.glob("*/run-*.json")):
        with open(path, encoding="utf-8") as handle:
            run = json.load(handle)
        out.setdefault(run["scenario"], {})[float(run["rate"])] = run
    return out


def ms(value):
    return "-" if value is None else f"{float(value):.1f}"


def pct(values):
    if not values:
        return "-"
    return f"{ms(values.get('p50'))}/{ms(values.get('p95'))}/{ms(values.get('p99'))}"


def resource(values):
    if not values:
        return "-"
    cpu = values.get("max_cpu_percent")
    mem = values.get("max_mem_mib")
    return f"{cpu if cpu is not None else '-'}% / {mem if mem is not None else '-'} MiB"


def success_ratio(run):
    k6 = run["k6"]
    rate = k6.get("http_reqs", {}).get("rate") or 0
    failed = k6.get("http_req_failed_rate") or 0
    return (rate * (1 - failed)) / run["rate"]


def sustainable(run):
    k6 = run["k6"]
    p95 = (k6.get("http_req_duration") or {}).get("p95") or 0
    failed = k6.get("http_req_failed_rate") or 0
    return p95 <= THRESHOLD_P95_MS and failed < THRESHOLD_ERROR and success_ratio(run) >= THRESHOLD_SUCCESS_RATIO


def bottleneck(run):
    if sustainable(run):
        return "-"
    fpm = run["resources"].get("fpm") or {}
    web = run["resources"].get("web") or {}
    mysql = run["resources"].get("mysql") or {}
    k6 = run.get("k6_host") or {}
    fpm_cpu = fpm.get("max_cpu_percent") or 0
    web_cpu = web.get("max_cpu_percent") or 0
    mysql_cpu = mysql.get("max_cpu_percent") or 0
    k6_cpu = k6.get("max_cpu_percent") or 0

    if fpm_cpu >= 180:
        return "PHP-FPM"
    if web_cpu >= 40:
        return "HTTP entry"
    if mysql_cpu >= 100:
        return "MySQL"
    if k6_cpu >= 300:
        return "k6 load generator"
    if success_ratio(run) < THRESHOLD_SUCCESS_RATIO:
        return "connection/queueing"
    return "latency"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", default="bench/results/wordpress-stress")
    parser.add_argument("--out", default="bench/results/wordpress-stress/summary.md")
    args = parser.parse_args()

    results = Path(args.results)
    data = {stack: load(results, stack) for stack in STACK_IDS}

    lines = ["# WordPress large stress: Nginx+FPM (W-A) vs Rust+FastCGI+FPM (W-B)\n"]
    lines.append(
        "Same `wordpress:6.8.3-php8.3-fpm` image, FPM pool (`max_children=8`), OPcache, "
        "2.5 CPU / 1.28 GiB web tier (web entry 0.5 CPU + FPM 2.0 CPU), isolated MySQL 8.4, "
        "one stack at a time. `static` is served by the entry (Nginx vs Rust); `php` is a "
        "lightweight `/bench-ping.php`; `home` and `api` exercise full WordPress. Data: 200 "
        "posts, 5 comments each, 20 categories, pretty permalinks, no page cache.\n"
    )
    lines.append(
        f"Sustainable = achieved success RPS ≥ {THRESHOLD_SUCCESS_RATIO*100:.0f}% of offered, "
        f"p95 ≤ {THRESHOLD_P95_MS:.0f} ms, error rate < {THRESHOLD_ERROR*100:.0f}%. "
        "k6 ran on the same host as the stacks; its CPU is reported, and a load-generator limit "
        "is called out explicitly.\n"
    )

    for scenario in SCENARIOS:
        rates = sorted(set().union(*[set(data[s].get(scenario, {})) for s in STACK_IDS]))
        if not rates:
            continue
        lines.append(f"## {scenario}\n")
        lines.append("| offered rps | W-A achieved/s | W-A p50/p95/p99 | W-A err% | W-A drop | W-A timeout | W-B achieved/s | W-B p50/p95/p99 | W-B err% | W-B drop | W-B timeout |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for rate in rates:
            row = [f"{rate:g}"]
            for stack in STACK_IDS:
                run = data[stack].get(scenario, {}).get(rate)
                if not run:
                    row += ["-", "-", "-", "-", "-", "-"]
                    continue
                k6 = run["k6"]
                achieved = (k6.get("http_reqs", {}).get("rate") or 0) * (1 - (k6.get("http_req_failed_rate") or 0))
                row += [
                    f"{achieved:.0f}",
                    pct(k6.get("http_req_duration")),
                    f"{(k6.get('http_req_failed_rate') or 0) * 100:.2f}",
                    str(k6.get("dropped_iterations")),
                    str(k6.get("timeouts")),
                ]
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

        lines.append("### Resources and k6 host\n")
        lines.append("| offered rps | W-A web CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-A k6 CPU | W-B web CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM | W-B k6 CPU |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for rate in rates:
            row = [f"{rate:g}"]
            for stack in STACK_IDS:
                run = data[stack].get(scenario, {}).get(rate)
                if not run:
                    row += ["-", "-", "-", "-"]
                    continue
                res = run["resources"]
                row += [
                    resource(res.get("web")),
                    resource(res.get("fpm")),
                    resource(res.get("mysql")),
                    f"{(run.get('k6_host') or {}).get('max_cpu_percent', '-')}%",
                ]
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    lines.append("## Sustainable RPS and first bottleneck\n")
    lines.append("| scenario | W-A sustainable | W-A bottleneck at first miss | W-B sustainable | W-B bottleneck at first miss |")
    lines.append("|---|---:|---|---:|---|")
    for scenario in SCENARIOS:
        row = [scenario]
        for stack in STACK_IDS:
            runs = data[stack].get(scenario, {})
            best = None
            first_miss = None
            for rate in sorted(runs):
                if sustainable(runs[rate]):
                    best = rate
                elif first_miss is None:
                    first_miss = runs[rate]
            row.append(f"{best:g}" if best else "-")
            row.append(bottleneck(first_miss) if first_miss else "not reached")
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")
    lines.append(
        "Static measures the HTTP entry only. `php` isolates FastCGI + PHP (no WordPress boot). "
        "`home`/`api` include WordPress + DB. When FPM CPU is near its 200% (2-core) cap, PHP-FPM "
        "is the limiter; when the web entry is near 50% (0.5-core cap), the entry is the limiter. "
        "Because k6 shares this host, a high k6 CPU with low server CPU means the load generator "
        "ran out of iterations rather than the stack."
    )

    document = "\n".join(lines) + "\n"
    Path(args.out).write_text(document, encoding="utf-8")
    print(document)

    aggregates = {
        stack: {scenario: {f"{rate:g}": run for rate, run in runs.items()} for scenario, runs in scenarios.items()}
        for stack, scenarios in data.items()
    }
    (results / "aggregates.json").write_text(json.dumps(aggregates, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
