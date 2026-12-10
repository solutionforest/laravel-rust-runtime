# Warm worker WEB_MODE comparison — basic vs Octane (`POST /api/echo`)

Same Laravel demo, same Rust IPC bridge, same 8 web workers and resource caps; only WEB_MODE differs. Octane is installed only in this test build.

| rate/s | basic p50/p95/p99 ms | basic dropped | basic app CPU / RAM | octane p50/p95/p99 ms | octane dropped | octane app CPU / RAM |
|---:|---:|---:|---:|---:|---:|---:|
| 25 | 3.9/4.8/8.3 | 0 | 41.4% / 534 MiB | 4.5/6.1/9.8 | 0 | 13.4% / 541 MiB |
| 100 | 3.3/4.7/16.8 | 0 | 33.8% / 540 MiB | 3.8/5.3/12.8 | 0 | 39.7% / 544 MiB |
| 300 | 1.3/2.6/18.7 | 0 | 44.2% / 548 MiB | 1.4/2.7/18.6 | 0 | 53.8% / 557 MiB |

- **basic**: resolved `basic`
- **octane**: resolved `octane v2.27.0`
