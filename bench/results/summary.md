# Laravel web-runtime comparison — Nginx/PHP-FPM vs Rust+PHP vs FrankenPHP/Octane

All stacks run the same Laravel source, `ResizeImageJob`, fixed JPEG samples, Redis queue, MySQL, 8 web workers and 2 native `queue:work` workers, with isolated databases/caches and matching per-tier CPU/RAM caps. Stack A uses the static-php-cli 8.3.32 CLI build behind PHP-FPM, B uses the same static PHP CLI behind the Rust IPC bridge, C uses FrankenPHP's own PHP 8.3 (ZTS) + Laravel Octane. Execution-mode and PHP/GD differences are recorded in each stack's `env.txt`.

## 1. HTTP control (`POST /api/echo`) p50/p95/p99 ms

| rate/s | A: Nginx + PHP-FPM | | B: Rust + warm PHP | | C: FrankenPHP + Octane |
|---:|---:|---:|---:|
| 25 | 38.0/40.6/43.5 (drop 0) | 3.6/4.5/6.9 (drop 0) | 4.7/5.9/8.0 (drop 0) |
| 100 | 4370.8/6050.1/6113.8 (drop 728) | 2.8/4.0/11.4 (drop 0) | 3.2/4.8/15.6 (drop 0) |
| 300 | 12911.3/18707.6/18883.8 (drop 3381) | 1.1/2.5/17.4 (drop 0) | 1.2/2.6/17.8 (drop 0) |

## 2. Resize dispatch (`POST /api/jobs/resize`) p50/p95/p99 ms

| rate/s | A: Nginx + PHP-FPM | | B: Rust + warm PHP | | C: FrankenPHP + Octane |
|---:|---:|---:|---:|
| 4 | 69.2/77.0/79.4 (acc 80, drop 0) | 16.1/22.3/40.7 (acc 81, drop 0) | 17.6/21.0/30.5 (acc 80, drop 0) |
| 20 | 58.1/63.5/67.0 (acc 400, drop 0) | 5.5/8.5/22.4 (acc 400, drop 0) | 5.6/8.4/18.4 (acc 400, drop 0) |
| 60 | 3945.5/6887.0/6952.9 (acc 932, drop 268) | 4.7/13.5/32.3 (acc 1201, drop 0) | 4.4/7.8/26.2 (acc 1201, drop 0) |
| 120 | 9690.6/13794.6/13855.6 (acc 1173, drop 1228) | 4.2/16.5/66.9 (acc 2401, drop 0) | 4.1/10.6/58.6 (acc 2401, drop 0) |

## 3. Server-side queue metrics (from `resize_jobs` timestamps)

queue wait = started − received; resize = GD pipeline; e2e = finished − received.

| stack | rate/s | jobs | done/s | fail % | queue p50/p95/p99 | resize p50/p95/p99 | e2e p50/p95/p99 | backlog@end | drain s | remaining | dropped |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 4 | 80 | 4.04 | 0.00 | 15.0/18.1/25.9 | 15.0/16.0/16.2 | 33.0/39.0/45.0 | 0 | 0.05 | 0 | 0 |
| A | 20 | 401 | 19.24 | 0.00 | 14.0/17.0/19.0 | 15.0/16.0/17.0 | 33.0/38.0/41.0 | 0 | 0.05 | 0 | 0 |
| A | 60 | 932 | 34.77 | 0.00 | 85.0/118.0/137.7 | 16.0/18.0/24.7 | 106.0/140.0/157.4 | 0 | 0.05 | 0 | 268 |
| A | 120 | 1186 | 34.16 | 0.00 | 85.0/119.0/136.3 | 16.0/18.0/24.0 | 106.0/142.0/157.2 | 0 | 0.05 | 0 | 1228 |
| B | 4 | 81 | 4.04 | 0.00 | 14.0/20.0/22.0 | 35.0/44.0/46.2 | 56.0/69.0/71.2 | 0 | 0.01 | 0 | 0 |
| B | 20 | 401 | 19.75 | 0.00 | 5.0/8.0/9.0 | 15.0/16.0/19.0 | 25.0/28.0/30.0 | 0 | 0.01 | 0 | 0 |
| B | 60 | 1209 | 58.02 | 0.00 | 4.0/57.8/119.9 | 16.0/17.0/18.0 | 25.0/80.6/145.8 | 0 | 0.0 | 0 | 0 |
| B | 120 | 2401 | 82.09 | 0.00 | 5082.0/8777.0/9124.0 | 16.0/17.0/18.0 | 5102.0/8798.0/9145.0 | 747 | 9.2 | 0 | 0 |
| C | 4 | 80 | 4.04 | 0.00 | 14.0/18.0/19.2 | 30.0/35.0/37.0 | 51.0/60.0/61.2 | 0 | 0.01 | 0 | 0 |
| C | 20 | 400 | 20.03 | 0.00 | 5.0/7.0/12.0 | 12.0/13.0/14.0 | 21.0/24.0/30.0 | 0 | 0.0 | 0 | 0 |
| C | 60 | 1212 | 57.91 | 0.00 | 4.0/7.0/10.0 | 12.0/13.0/14.0 | 20.0/25.0/27.0 | 0 | 0.0 | 0 | 0 |
| C | 120 | 2401 | 102.43 | 0.00 | 1813.0/3215.0/3371.0 | 12.0/13.0/14.0 | 1828.0/3229.0/3390.0 | 320 | 3.59 | 0 | 0 |

## 4. Completion throughput and end-to-end p95

| rate/s | A: Nginx + PHP-FPM done/s / e2e p95 / backlog@end | B: Rust + warm PHP done/s / e2e p95 / backlog@end | C: FrankenPHP + Octane done/s / e2e p95 / backlog@end |
|---:|---:|---:|---:|
| 4 | 4.04 / 39.05 ms / 0 | 4.04 / 69.0 ms / 0 | 4.04 / 60.05 ms / 0 |
| 20 | 19.24 / 38.0 ms / 0 | 19.75 / 28.0 ms / 0 | 20.03 / 24.0 ms / 0 |
| 60 | 34.77 / 140.0 ms / 0 | 58.02 / 80.6 ms / 0 | 57.91 / 25.0 ms / 0 |
| 120 | 34.16 / 142.0 ms / 0 | 82.09 / 8798.0 ms / 747 | 102.43 / 3229.0 ms / 320 |
