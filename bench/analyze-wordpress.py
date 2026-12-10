#!/usr/bin/env python3
"""Combine W-A/W-B WordPress k6 results into a Markdown report."""

import argparse
import json
from pathlib import Path

STACKS = [("a", "W-A Nginx+FPM"), ("b", "W-B Rust+FastCGI+FPM")]
SCENARIOS = ["static", "home", "post", "api", "search", "admin"]
STACK_IDS = [stack for stack, _ in STACKS]
LABEL = dict(STACKS)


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


def metric(value):
    return "-" if value is None else f"{value}"


def resource(values, kind):
    entry = values.get(kind) or {}
    cpu = entry.get("max_cpu_percent")
    mem = entry.get("max_mem_mib")
    if cpu is None and mem is None:
        return "-"
    return f"{cpu if cpu is not None else '-'}% / {mem if mem is not None else '-'} MiB"


def saturation(runs):
    for rate in sorted(runs):
        run = runs[rate]
        k6 = run["k6"]
        dropped = k6.get("dropped_iterations") or 0
        failed = k6.get("http_req_failed_rate") or 0
        p95 = (k6.get("http_req_duration") or {}).get("p95") or 0
        if dropped > 0 or failed > 0.01 or p95 > 1000:
            return rate
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", default="bench/results/wordpress")
    parser.add_argument("--out", default="bench/results/wordpress/summary.md")
    args = parser.parse_args()

    results = Path(args.results)
    data = {stack: load(results, stack) for stack in STACK_IDS}

    lines = ["# WordPress: Nginx+FPM (W-A) vs Rust+FastCGI+FPM (W-B)\n"]
    lines.append(
        "Both stacks use `wordpress:6.8.3-php8.3-fpm`, the same FPM pool "
        "(`pm.max_children=8`), the same OPcache settings, 2.5 CPU / 1.28 GiB web tier, "
        "8 web workers, an isolated MySQL 8.4 and their own volumes. Only the HTTP "
        "entry differs: Nginx vs Rust. Data: 200 posts, 5 comments each, 20 categories, "
        "pretty permalinks. No page-cache plugin. Run one stack at a time.\n"
    )

    for scenario in SCENARIOS:
        rows = []
        for rate in sorted(set().union(*[set(data[s].get(scenario, {})) for s in STACK_IDS])):
            rows.append(rate)
        if not rows:
            continue
        lines.append(f"## {scenario}\n")
        lines.append("| rate/s | W-A p50/p95/p99 | W-A rps | W-A err% | W-A drop | W-B p50/p95/p99 | W-B rps | W-B err% | W-B drop |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for rate in rows:
            row = [f"{rate:g}"]
            for stack in STACK_IDS:
                run = data[stack].get(scenario, {}).get(rate)
                if not run:
                    row += ["-", "-", "-", "-"]
                    continue
                k6 = run["k6"]
                row.append(pct(k6.get("http_req_duration")))
                row.append(ms(k6.get("http_reqs", {}).get("rate")))
                row.append(f"{(k6.get('http_req_failed_rate') or 0) * 100:.2f}")
                row.append(metric(k6.get("dropped_iterations")))
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

        lines.append("### Resources (peaks during each rate)\n")
        lines.append("| rate/s | W-A nginx CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-B Rust CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|")
        for rate in rows:
            row = [f"{rate:g}"]
            for stack in STACK_IDS:
                run = data[stack].get(scenario, {}).get(rate)
                if not run:
                    row += ["-", "-", "-"]
                    continue
                res = run["resources"]
                row += [resource(res, "web"), resource(res, "fpm"), resource(res, "mysql")]
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    lines.append("## Interpretation\n")
    for scenario in SCENARIOS:
        a_sat = saturation(data.get("a", {}).get(scenario, {}))
        b_sat = saturation(data.get("b", {}).get(scenario, {}))
        lines.append(f"- **{scenario}**: W-A saturates at `{a_sat or 'not reached'}`; W-B at `{b_sat or 'not reached'}`.")
    lines.append(
        "\nEach WordPress request bootstraps WordPress, so the warm-Laravel advantage does not "
        "apply. Compare W-A and W-B at the same rate: the delta is the HTTP entry overhead "
        "(Nginx vs Rust), while FPM CPU shows the PHP/WordPress share. Static CSS bypasses PHP "
        "in both stacks (Nginx static vs Rust static), so it isolates the server path."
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
