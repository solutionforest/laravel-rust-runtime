#!/usr/bin/env python3
"""Verify a running embedded deployment using its HTTP endpoints."""

import json

from smoke_test import get_json, http, jpeg_dimensions, wait_for


def main():
    health = wait_for(
        lambda: (data := get_json("/healthz")) and data.get("web_worker_connected") and data,
        "warm PHP connection",
        timeout=120,
    )
    assert health["target_arch"] in ("x86_64", "aarch64")
    assert health["queue_connection"] == "database"
    assert health["schedule_enabled"]

    baseline = wait_for(lambda: get_json("/api/status"), "Laravel and its database")
    assert baseline["queue"]["connection"] == "database"
    assert baseline["queue"]["error"] is None

    status, _, body = http("/")
    assert status == 200 and b"Laravel on Rust supervisor" in body
    print("PASS Web: Rust serves the Laravel dashboard through embedded PHP", flush=True)

    status, _, body = http(
        "/api/jobs/resize", method="POST", body={"sample": "landscape-1600x1200.jpg"}
    )
    assert status == 202, (status, body)
    job_id = json.loads(body)["job_id"]
    job = wait_for(
        lambda: (data := get_json(f"/api/jobs/{job_id}"))
        and data["status"] in ("done", "failed") and data,
        "terminal resize job",
    )
    assert job["status"] == "done", job
    status, _, thumbnail = http(f"/api/jobs/{job_id}/thumbnail")
    assert status == 200 and jpeg_dimensions(thumbnail) == (320, 240)
    print("PASS Queue: MySQL-backed job produced a 320×240 JPEG", flush=True)

    heartbeat = baseline["heartbeat"]["count"]
    wait_for(
        lambda: (data := get_json("/api/status")) and data["heartbeat"]["count"] > heartbeat,
        "scheduled heartbeat recorded in MySQL",
        timeout=90,
    )
    print("PASS Schedule: Rust invoked Laravel and advanced the database heartbeat", flush=True)


if __name__ == "__main__":
    main()
