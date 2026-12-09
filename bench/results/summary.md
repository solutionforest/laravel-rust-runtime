# Laravel queue A/B benchmark — stack A (Nginx + PHP-FPM) vs stack B (Rust supervisor + warm PHP)

Both stacks run the same Laravel source, `ResizeImageJob`, fixed JPEG samples, Redis queue, MySQL, 2 native `queue:work` workers, and the same static-php-cli **8.3.32** build (GD 2.1.0, libjpeg 6b). Stack A web = PHP-FPM with 8 children; stack B web = 8 warm PHP CLI workers behind the Rust HTTP bridge. Measured on the same host; stacks run one at a time with isolated MySQL/Redis/volumes.

## 1. HTTP control (`POST /api/echo`) — k6 constant arrival rate

| rate/s | A p50/p95/p99 ms | A failed % | A dropped | B p50/p95/p99 ms | B failed % | B dropped |
|---:|---:|---:|---:|---:|---:|---:|
| 25 | 42.1/50.8/58.7 | 0.00 | 0 | 3.1/4.6/7.4 | 0.00 | 0 |
| 100 | 4812.7/5890.0/5994.7 | 0.00 | 755 | 2.4/4.2/17.3 | 0.00 | 0 |
| 300 | 12655.7/18391.7/18501.8 | 0.00 | 3357 | 1.2/4.0/21.3 | 0.00 | 0 |

## 2. Resize dispatch latency (`POST /api/jobs/resize`, k6)

| rate/s | A dispatch p50/p95/p99 ms | A accepted | A dropped | B dispatch p50/p95/p99 ms | B accepted | B dropped |
|---:|---:|---:|---:|---:|---:|---:|
| 4 | 63.0/82.5/162.0 | 81 | 0 | 16.3/25.3/43.7 | 81 | 0 |
| 20 | 58.2/63.6/67.1 | 400 | 0 | 5.7/21.2/58.9 | 401 | 0 |
| 60 | 3900.9/6860.2/6900.6 | 932 | 269 | 5.5/50.0/132.6 | 1200 | 0 |
| 120 | 9731.5/13799.7/13870.6 | 1174 | 1227 | 5.8/37.2/84.0 | 2400 | 0 |

## 3. Server-side queue metrics (from `resize_jobs` server timestamps)

queue wait = started − received; resize = GD pipeline; end-to-end = finished − received.

| stack | rate/s | server jobs | done/s | fail % | queue p50/p95/p99 ms | resize p50/p95/p99 ms | e2e p50/p95/p99 ms | backlog@end | drain s | remaining | k6 dropped |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 4 | 81 | 4.04 | 0.00 | 16.0/32.0/101.6 | 16.0/17.0/19.2 | 35.0/51.0/132.0 | 0 | 0.05 | 0 | 0 |
| A | 20 | 402 | 19.32 | 0.00 | 14.0/17.0/20.0 | 16.0/16.0/17.0 | 33.0/37.0/39.0 | 0 | 0.05 | 0 | 0 |
| A | 60 | 932 | 34.79 | 0.00 | 84.0/113.0/123.7 | 16.0/18.0/25.0 | 105.0/135.0/145.0 | 0 | 0.05 | 0 | 269 |
| A | 120 | 1180 | 34.24 | 0.00 | 84.0/114.0/127.0 | 16.0/18.0/24.0 | 104.0/136.0/148.2 | 0 | 0.05 | 0 | 1227 |
| B | 4 | 81 | 4.04 | 0.00 | 14.0/20.0/27.0 | 29.0/43.0/44.2 | 53.0/69.0/73.2 | 0 | 0.01 | 0 | 0 |
| B | 20 | 401 | 20.03 | 0.00 | 5.0/11.0/99.0 | 15.0/16.0/17.0 | 25.0/35.0/144.0 | 0 | 0.01 | 0 | 0 |
| B | 60 | 1204 | 58.69 | 0.00 | 59.0/506.0/672.0 | 16.0/17.0/18.0 | 81.5/529.4/694.9 | 0 | 0.01 | 0 | 0 |
| B | 120 | 2431 | 73.07 | 0.00 | 6590.0/11812.5/12217.4 | 16.0/17.0/18.0 | 6724.0/11831.5/12235.7 | 989 | 12.27 | 0 | 0 |

## 4. A vs B — completion throughput and end-to-end latency

| rate/s | A done/s | B done/s | A e2e p95 ms | B e2e p95 ms | A backlog@end | B backlog@end | A dropped | B dropped |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | 4.04 | 4.04 | 51.0 | 69.0 | 0 | 0 | 0 | 0 |
| 20 | 19.32 | 20.03 | 37.0 | 35.0 | 0 | 0 | 0 | 0 |
| 60 | 34.79 | 58.69 | 135.0 | 529.4 | 0 | 0 | 269 | 0 |
| 120 | 34.24 | 73.07 | 136.0 | 11831.5 | 0 | 989 | 1227 | 0 |
