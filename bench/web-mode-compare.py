#!/usr/bin/env python3
"""Run the k6 HTTP-control workload against one WEB_MODE (basic or octane)."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import ResourceSampler, compact_k6, get_json, run_k6, wait_ready  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=["basic", "octane"])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--rates", default="25,100,300")
    parser.add_argument("--duration", default="15s")
    parser.add_argument("--stats-prefix", default="")
    args = parser.parse_args()

    out = Path(args.out)
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    base = args.base_url.rstrip("/")
    rates = [float(value) for value in args.rates.split(",") if value.strip()]

    wait_ready(base)
    health = get_json(base, "/healthz") or {}

    # Warm up the worker/Kernel before measuring.
    run_k6("control.js", base, 10, "10s", raw / "warmup.json", raw / "warmup.log")

    for rate in rates:
        label = f"{rate:g}"
        sampler = ResourceSampler(args.stats_prefix) if args.stats_prefix else None
        if sampler:
            sampler.start()

        summary = run_k6(
            "control.js", base, rate, args.duration,
            raw / f"k6-{label}.json", raw / f"k6-{label}.log",
        )
        resources = sampler.stop() if sampler else {}

        with open(out / f"run-{label}.json", "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "mode": args.mode,
                    "rate": rate,
                    "duration": args.duration,
                    "resolved_mode": health.get("web_mode_resolved"),
                    "k6": compact_k6(summary),
                    "resources": resources,
                },
                handle,
                indent=2,
            )

    with open(out / "meta.json", "w", encoding="utf-8") as handle:
        json.dump(
            {
                "mode": args.mode,
                "base_url": base,
                "configured_mode": health.get("web_mode"),
                "resolved_mode": health.get("web_mode_resolved"),
                "rates": rates,
                "duration": args.duration,
            },
            handle,
            indent=2,
        )
    print(f"[web-mode] {args.mode}: resolved={health.get('web_mode_resolved')} -> {out}")


if __name__ == "__main__":
    main()
