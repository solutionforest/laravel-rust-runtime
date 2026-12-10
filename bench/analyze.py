#!/usr/bin/env python3
"""Combine stack A/B/C raw benchmark results into Markdown + JSON aggregates.

A = Nginx + PHP-FPM, B = Rust supervisor + warm PHP CLI workers,
C = FrankenPHP + Laravel Octane.
"""

import argparse
import json
from pathlib import Path

STACKS = [
    ("a", "A: Nginx + PHP-FPM"),
    ("b", "B: Rust + warm PHP"),
    ("c", "C: FrankenPHP + Octane"),
]
STACK_IDS = [stack for stack, _ in STACKS]
LABEL = dict(STACKS)


def load_runs(results_dir, stack, kind):
    runs = {}
    for path in sorted((results_dir / stack).glob(f"run-{kind}-*.json")):
        with open(path, encoding="utf-8") as handle:
            run = json.load(handle)
        runs[float(run["rate"])] = run
    return runs


def ms(value):
    return "-" if value is None else f"{float(value):.1f}"


def pct(values):
    if not values:
        return "-"
    return f"{ms(values.get('p50'))}/{ms(values.get('p95'))}/{ms(values.get('p99'))}"


def ok(value):
    return "-" if value is None else f"{value}"


def active_stacks(results):
    return [stack for stack in STACK_IDS if (results / stack).is_dir()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", default="bench/results")
    parser.add_argument("--out", default="bench/results/summary.md")
    args = parser.parse_args()

    results = Path(args.results)
    stacks = active_stacks(results)

    control = {stack: load_runs(results, stack, "control") for stack in stacks}
    resize = {stack: load_runs(results, stack, "resize") for stack in stacks}

    lines = []
    lines.append("# Laravel web-runtime comparison — Nginx/PHP-FPM vs Rust+PHP vs FrankenPHP/Octane\n")
    lines.append(
        "All stacks run the same Laravel source, `ResizeImageJob`, fixed JPEG samples, "
        "Redis queue, MySQL, 8 web workers and 2 native `queue:work` workers, with "
        "isolated databases/caches and matching per-tier CPU/RAM caps. Stack A uses the "
        "static-php-cli 8.3.32 CLI build behind PHP-FPM, B uses the same static PHP CLI "
        "behind the Rust IPC bridge, C uses FrankenPHP's own PHP 8.3 (ZTS) + Laravel "
        "Octane. Execution-mode and PHP/GD differences are recorded in each stack's "
        "`env.txt`.\n"
    )

    # --- HTTP control ---
    lines.append("## 1. HTTP control (`POST /api/echo`) p50/p95/p99 ms\n")
    header = "| rate/s | " + " | ".join(f"{LABEL[s]} |" for s in stacks)
    lines.append(header)
    lines.append("|---:|" + "---:|" * len(stacks))
    for rate in sorted(set().union(*[set(control[s]) for s in stacks])):
        row = [f"{rate:g}"]
        for stack in stacks:
            run = control[stack].get(rate)
            if not run:
                row.append("-")
                continue
            k6 = run["k6"]
            row.append(f"{pct(k6.get('http_req_duration'))} (drop {ok(k6.get('dropped_iterations'))})")
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # --- resize dispatch ---
    lines.append("## 2. Resize dispatch (`POST /api/jobs/resize`) p50/p95/p99 ms\n")
    lines.append(header)
    lines.append("|---:|" + "---:|" * len(stacks))
    for rate in sorted(set().union(*[set(resize[s]) for s in stacks])):
        row = [f"{rate:g}"]
        for stack in stacks:
            run = resize[stack].get(rate)
            if not run:
                row.append("-")
                continue
            k6 = run["k6"]
            row.append(f"{pct(k6.get('resize_dispatch_ms'))} (acc {ok(k6.get('resize_accepted'))}, drop {ok(k6.get('dropped_iterations'))})")
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # --- server side, one stack per block ---
    lines.append("## 3. Server-side queue metrics (from `resize_jobs` timestamps)\n")
    lines.append("queue wait = started − received; resize = GD pipeline; e2e = finished − received.\n")
    lines.append(
        "| stack | rate/s | jobs | done/s | fail % | queue p50/p95/p99 | resize p50/p95/p99 "
        "| e2e p50/p95/p99 | backlog@end | drain s | remaining | dropped |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for stack in stacks:
        for rate in sorted(resize[stack]):
            run = resize[stack][rate]
            server = run["server"]
            row = [
                LABEL[stack].split(":")[0],
                f"{rate:g}",
                ok(server.get("jobs_seen_by_server")),
                ok(server.get("completed_per_second")),
                f"{(server.get('failure_rate') or 0) * 100:.2f}",
                pct(server.get("queue_wait_ms")),
                pct(server.get("resize_ms")),
                pct(server.get("total_ms")),
                ok(run.get("backlog_at_load_end")),
                ok(run.get("drain_seconds")),
                ok(run.get("remaining_after_drain")),
                ok(run["k6"].get("dropped_iterations")),
            ]
            lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # --- throughput + e2e comparison ---
    lines.append("## 4. Completion throughput and end-to-end p95\n")
    lines.append("| rate/s | " + " | ".join(f"{LABEL[s]} done/s / e2e p95 / backlog@end" for s in stacks) + " |")
    lines.append("|---:|" + "---:|" * len(stacks))
    for rate in sorted(set().union(*[set(resize[s]) for s in stacks])):
        row = [f"{rate:g}"]
        for stack in stacks:
            run = resize[stack].get(rate)
            if not run:
                row.append("-")
                continue
            server = run["server"]
            row.append(
                f"{ok(server.get('completed_per_second'))} / "
                f"{ok(server.get('total_ms', {}).get('p95'))} ms / "
                f"{ok(run.get('backlog_at_load_end'))}"
            )
        lines.append("| " + " | ".join(row) + " |")

    document = "\n".join(lines) + "\n"
    Path(args.out).write_text(document, encoding="utf-8")
    print(document)

    aggregates = {
        "control": {stack: {f"{rate:g}": run for rate, run in runs.items()} for stack, runs in control.items()},
        "resize": {stack: {f"{rate:g}": run for rate, run in runs.items()} for stack, runs in resize.items()},
    }
    (results / "aggregates.json").write_text(json.dumps(aggregates, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
