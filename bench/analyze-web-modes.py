#!/usr/bin/env python3
"""Combine basic vs octane k6 control results into a Markdown table + JSON."""

import argparse
import json
from pathlib import Path

MODES = ["basic", "octane"]


def load(results, mode):
    runs = {}
    directory = results / mode
    if not directory.is_dir():
        return runs
    for path in sorted(directory.glob("run-*.json")):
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


def app_container(resources):
    for name, values in (resources or {}).items():
        if "-app-1" in name or name.endswith("-app"):
            return values
    return {}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", default="bench/results/web-modes")
    parser.add_argument("--out", default="bench/results/web-modes/summary.md")
    args = parser.parse_args()

    results = Path(args.results)
    data = {mode: load(results, mode) for mode in MODES}
    rates = sorted(set().union(*[set(runs) for runs in data.values()]))

    lines = ["# Warm worker WEB_MODE comparison — basic vs Octane (`POST /api/echo`)\n"]
    lines.append(
        "Same Laravel demo, same Rust IPC bridge, same 8 web workers and resource caps; "
        "only WEB_MODE differs. Octane is installed only in this test build.\n"
    )
    lines.append("| rate/s | basic p50/p95/p99 ms | basic dropped | basic app CPU / RAM | octane p50/p95/p99 ms | octane dropped | octane app CPU / RAM |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|")

    for rate in rates:
        row = [f"{rate:g}"]
        for mode in MODES:
            run = data[mode].get(rate)
            if not run:
                row += ["-", "-", "-"]
                continue
            k6 = run["k6"]
            app = app_container(run.get("resources"))
            cpu = app.get("max_cpu_percent")
            mem = app.get("max_mem_mib")
            row.append(pct(k6.get("http_req_duration")))
            row.append(str(k6.get("dropped_iterations")))
            row.append(f"{'-' if cpu is None else f'{cpu:.1f}%'} / {'-' if mem is None else f'{mem:.0f} MiB'}")
        lines.append("| " + " | ".join(row) + " |")

    lines.append("")
    for mode in MODES:
        meta_path = results / mode / "meta.json"
        if meta_path.is_file():
            with open(meta_path, encoding="utf-8") as handle:
                meta = json.load(handle)
            lines.append(f"- **{mode}**: resolved `{meta.get('resolved_mode')}`")

    document = "\n".join(lines) + "\n"
    Path(args.out).write_text(document, encoding="utf-8")
    print(document)

    aggregates = {mode: {f"{rate:g}": run for rate, run in runs.items()} for mode, runs in data.items()}
    (results / "aggregates.json").write_text(json.dumps(aggregates, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
