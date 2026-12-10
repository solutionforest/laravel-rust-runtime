#!/usr/bin/env python3
"""Combine stack A/B raw benchmark results into Markdown + JSON aggregates."""

import argparse
import json
from pathlib import Path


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", default="bench/results")
    parser.add_argument("--out", default="bench/results/summary.md")
    args = parser.parse_args()

    results = Path(args.results)
    control = {stack: load_runs(results, stack, "control") for stack in ("a", "b")}
    resize = {stack: load_runs(results, stack, "resize") for stack in ("a", "b")}

    lines = []
    lines.append("# Laravel queue A/B benchmark — stack A (Nginx + PHP-FPM) vs stack B (Rust supervisor + warm PHP)\n")
    lines.append(
        "Both stacks run the same Laravel source, `ResizeImageJob`, fixed JPEG samples, "
        "Redis queue, MySQL, 2 native `queue:work` workers, and the same static-php-cli "
        "**8.3.32** build (GD 2.1.0, libjpeg 6b). Stack A web = PHP-FPM with 8 children; "
        "stack B web = 8 warm PHP CLI workers behind the Rust HTTP bridge. Measured on the "
        "same host; stacks run one at a time with isolated MySQL/Redis/volumes.\n"
    )

    # --- HTTP control ---
    lines.append("## 1. HTTP control (`POST /api/echo`) — k6 constant arrival rate\n")
    lines.append("| rate/s | A p50/p95/p99 ms | A failed % | A dropped | B p50/p95/p99 ms | B failed % | B dropped |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|")
    for rate in sorted(set(control["a"]) | set(control["b"])):
        row = [f"{rate:g}"]
        for stack in ("a", "b"):
            run = control[stack].get(rate)
            if not run:
                row += ["-", "-", "-"]
                continue
            k6 = run["k6"]
            row.append(pct(k6.get("http_req_duration")))
            row.append(f"{(k6.get('http_req_failed_rate') or 0) * 100:.2f}")
            row.append(ok(k6.get("dropped_iterations")))
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # --- resize dispatch (k6) ---
    lines.append("## 2. Resize dispatch latency (`POST /api/jobs/resize`, k6)\n")
    lines.append("| rate/s | A dispatch p50/p95/p99 ms | A accepted | A dropped | B dispatch p50/p95/p99 ms | B accepted | B dropped |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|")
    for rate in sorted(set(resize["a"]) | set(resize["b"])):
        row = [f"{rate:g}"]
        for stack in ("a", "b"):
            run = resize[stack].get(rate)
            if not run:
                row += ["-", "-", "-"]
                continue
            k6 = run["k6"]
            row.append(pct(k6.get("resize_dispatch_ms")))
            row.append(ok(k6.get("resize_accepted")))
            row.append(ok(k6.get("dropped_iterations")))
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # --- server-side full table per stack ---
    lines.append("## 3. Server-side queue metrics (from `resize_jobs` server timestamps)\n")
    lines.append("queue wait = started − received; resize = GD pipeline; end-to-end = finished − received.\n")
    lines.append(
        "| stack | rate/s | server jobs | done/s | fail % | queue p50/p95/p99 ms | resize p50/p95/p99 ms "
        "| e2e p50/p95/p99 ms | backlog@end | drain s | remaining | k6 dropped |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for stack in ("a", "b"):
        for rate in sorted(resize[stack]):
            run = resize[stack][rate]
            server = run["server"]
            row = [
                stack.upper(),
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

    # --- direct A vs B comparison ---
    lines.append("## 4. A vs B — completion throughput and end-to-end latency\n")
    lines.append("| rate/s | A done/s | B done/s | A e2e p95 ms | B e2e p95 ms | A backlog@end | B backlog@end | A dropped | B dropped |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for rate in sorted(set(resize["a"]) | set(resize["b"])):
        row = [f"{rate:g}"]
        for key in ("completed_per_second",):
            for stack in ("a", "b"):
                run = resize[stack].get(rate)
                row.append(ok(run["server"].get(key)) if run else "-")
        for stack in ("a", "b"):
            run = resize[stack].get(rate)
            row.append(ok(run["server"].get("total_ms", {}).get("p95")) if run else "-")
        for stack in ("a", "b"):
            run = resize[stack].get(rate)
            row.append(ok(run.get("backlog_at_load_end")) if run else "-")
        for stack in ("a", "b"):
            run = resize[stack].get(rate)
            row.append(ok(run["k6"].get("dropped_iterations")) if run else "-")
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
