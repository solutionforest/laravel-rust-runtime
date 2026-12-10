# WordPress large stress: Nginx+FPM (W-A) vs Rust+FastCGI+FPM (W-B)

Same `wordpress:6.8.3-php8.3-fpm` image, FPM pool (`max_children=8`), OPcache, 2.5 CPU / 1.28 GiB web tier (web entry 0.5 CPU + FPM 2.0 CPU), isolated MySQL 8.4, one stack at a time. `static` is served by the entry (Nginx vs Rust); `php` is a lightweight `/bench-ping.php`; `home` and `api` exercise full WordPress. Data: 200 posts, 5 comments each, 20 categories, pretty permalinks, no page cache.

Sustainable = achieved success RPS ≥ 99% of offered, p95 ≤ 200 ms, error rate < 1%. k6 ran on the same host as the stacks; its CPU is reported, and a load-generator limit is called out explicitly.

## static

| offered rps | W-A achieved/s | W-A p50/p95/p99 | W-A err% | W-A drop | W-A timeout | W-B achieved/s | W-B p50/p95/p99 | W-B err% | W-B drop | W-B timeout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 1000 | 0.4/0.7/1.8 | 0.00 | 0 | 0 | 1000 | 0.4/0.8/2.0 | 0.00 | 0 | 0 |
| 5000 | 5000 | 0.1/0.2/0.4 | 0.00 | 0 | 0 | 5000 | 0.1/0.2/0.6 | 0.00 | 0 | 0 |
| 10000 | 9996 | 0.1/0.2/0.9 | 0.00 | 39 | 0 | 9936 | 0.2/26.0/40.4 | 0.00 | 525 | 0 |
| 20000 | 4890 | 189.7/552.4/860.3 | 0.00 | 74238 | 0 | 7977 | 357.5/767.7/1007.0 | 0.00 | 116415 | 0 |

### Resources and k6 host

| offered rps | W-A web CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-A k6 CPU | W-B web CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM | W-B k6 CPU |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 11.0% / 11.0 MiB | 2.5% / 52.0 MiB | 3.5% / 465.0 MiB | 46.8% | 17.4% / 5.5 MiB | 1.0% / 43.0 MiB | 2.2% / 458.3 MiB | 50.7% |
| 5000 | 16.2% / 13.1 MiB | 1.7% / 51.8 MiB | 2.1% / 465.2 MiB | 62.1% | 25.0% / 6.8 MiB | 1.0% / 42.8 MiB | 0.4% / 458.5 MiB | 64.9% |
| 10000 | 36.6% / 11.5 MiB | 1.8% / 51.7 MiB | 2.6% / 465.0 MiB | 127.1% | 52.8% / 21.3 MiB | 1.0% / 43.2 MiB | 2.2% / 457.5 MiB | 126.0% |
| 20000 | 53.8% / 15.5 MiB | 2.7% / 58.1 MiB | 4.1% / 460.9 MiB | 297.0% | 52.8% / 138.3 MiB | 1.0% / 43.1 MiB | 2.3% / 457.6 MiB | 292.6% |

## php

| offered rps | W-A achieved/s | W-A p50/p95/p99 | W-A err% | W-A drop | W-A timeout | W-B achieved/s | W-B p50/p95/p99 | W-B err% | W-B drop | W-B timeout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 0.9/1.5/2.3 | 0.00 | 0 | 0 | 100 | 0.9/1.4/2.1 | 0.00 | 0 | 0 |
| 500 | 500 | 0.6/1.1/2.3 | 0.00 | 0 | 0 | 500 | 0.7/1.1/1.7 | 0.00 | 0 | 0 |
| 1000 | 1000 | 0.5/0.8/2.3 | 0.00 | 2 | 0 | 1000 | 0.5/0.9/2.1 | 0.00 | 0 | 0 |
| 5000 | 5000 | 0.2/0.3/0.7 | 0.00 | 0 | 0 | 5000 | 0.2/0.3/1.6 | 0.00 | 0 | 0 |

### Resources and k6 host

| offered rps | W-A web CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-A k6 CPU | W-B web CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM | W-B k6 CPU |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 4.0% / 13.7 MiB | 2.9% / 56.0 MiB | 3.6% / 461.6 MiB | 11.3% | 5.5% / 134.4 MiB | 3.9% / 41.8 MiB | 3.5% / 457.8 MiB | 15.4% |
| 500 | 9.1% / 13.1 MiB | 9.9% / 48.2 MiB | 2.5% / 461.8 MiB | 27.3% | 11.3% / 134.8 MiB | 8.5% / 42.0 MiB | 3.2% / 457.0 MiB | 32.2% |
| 1000 | 12.1% / 12.9 MiB | 13.0% / 48.8 MiB | 3.0% / 462.5 MiB | 42.5% | 17.7% / 134.7 MiB | 13.6% / 41.7 MiB | 3.7% / 457.0 MiB | 43.1% |
| 5000 | 24.8% / 13.5 MiB | 29.7% / 48.4 MiB | 2.4% / 462.0 MiB | 65.3% | 27.4% / 134.8 MiB | 22.5% / 41.8 MiB | 2.1% / 457.2 MiB | 71.9% |

## home

| offered rps | W-A achieved/s | W-A p50/p95/p99 | W-A err% | W-A drop | W-A timeout | W-B achieved/s | W-B p50/p95/p99 | W-B err% | W-B drop | W-B timeout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 21.1/27.7/51.8 | 0.00 | 0 | 0 | 100 | 21.4/24.7/33.6 | 0.00 | 0 | 0 |
| 500 | 95 | 4974.6/5697.8/5781.6 | 0.00 | 4391 | 0 | 101 | 4909.5/5194.2/5200.8 | 0.00 | 4300 | 0 |
| 1000 | 94 | 5385.1/5497.7/5509.5 | 0.00 | 10379 | 0 | 101 | 4875.8/5177.8/5190.6 | 0.00 | 10275 | 0 |
| 5000 | 100 | 9812.3/10086.5/10098.5 | 0.00 | 57785 | 0 | 102 | 9777.3/9996.8/10004.2 | 0.00 | 57773 | 0 |

### Resources and k6 host

| offered rps | W-A web CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-A k6 CPU | W-B web CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM | W-B k6 CPU |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 1.9% / 13.9 MiB | 206.4% / 71.9 MiB | 16.2% / 463.0 MiB | 13.5% | 3.4% / 133.9 MiB | 205.7% / 74.6 MiB | 16.1% / 460.8 MiB | 10.6% |
| 500 | 3.2% / 18.6 MiB | 210.6% / 106.0 MiB | 20.0% / 466.7 MiB | 33.9% | 4.8% / 134.0 MiB | 209.2% / 96.4 MiB | 17.8% / 463.3 MiB | 45.9% |
| 1000 | 3.2% / 19.7 MiB | 208.1% / 107.4 MiB | 17.1% / 467.1 MiB | 49.3% | 6.1% / 134.2 MiB | 209.2% / 96.0 MiB | 17.9% / 464.2 MiB | 55.0% |
| 5000 | 2.1% / 26.2 MiB | 212.1% / 107.4 MiB | 17.5% / 468.1 MiB | 116.4% | 3.0% / 136.7 MiB | 212.1% / 96.7 MiB | 19.8% / 466.7 MiB | 109.6% |

## api

| offered rps | W-A achieved/s | W-A p50/p95/p99 | W-A err% | W-A drop | W-A timeout | W-B achieved/s | W-B p50/p95/p99 | W-B err% | W-B drop | W-B timeout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 14.1/16.9/19.1 | 0.00 | 0 | 0 | 100 | 15.5/18.8/21.2 | 0.00 | 0 | 0 |
| 500 | 162 | 3082.3/3182.7/3190.0 | 0.00 | 3549 | 0 | 162 | 3013.0/3105.4/3181.4 | 0.00 | 3545 | 0 |
| 1000 | 158 | 3129.3/3285.8/3293.7 | 0.00 | 9611 | 0 | 157 | 3100.3/3303.7/3399.9 | 0.00 | 9578 | 0 |
| 5000 | 158 | 6291.0/6478.1/6487.2 | 0.00 | 57095 | 0 | 155 | 6225.3/6580.9/6590.3 | 0.00 | 57183 | 0 |

### Resources and k6 host

| offered rps | W-A web CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-A k6 CPU | W-B web CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM | W-B k6 CPU |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 3.5% / 21.9 MiB | 129.9% / 76.1 MiB | 16.4% / 467.2 MiB | 12.4% | 3.4% / 136.6 MiB | 147.8% / 67.3 MiB | 20.0% / 470.3 MiB | 14.0% |
| 500 | 4.3% / 24.3 MiB | 211.3% / 93.9 MiB | 24.1% / 467.2 MiB | 43.9% | 4.9% / 136.4 MiB | 212.3% / 94.3 MiB | 24.7% / 471.8 MiB | 46.2% |
| 1000 | 3.5% / 23.5 MiB | 208.5% / 94.1 MiB | 23.6% / 467.4 MiB | 58.9% | 5.9% / 136.5 MiB | 215.5% / 94.2 MiB | 27.0% / 475.2 MiB | 54.0% |
| 5000 | 3.9% / 24.5 MiB | 210.0% / 93.6 MiB | 24.2% / 468.7 MiB | 113.2% | 4.2% / 136.5 MiB | 211.9% / 94.2 MiB | 25.2% / 476.3 MiB | 115.0% |

## Sustainable RPS and first bottleneck

| scenario | W-A sustainable | W-A bottleneck at first miss | W-B sustainable | W-B bottleneck at first miss |
|---|---:|---|---:|---|
| static | 10000 | HTTP entry | 10000 | HTTP entry |
| php | 5000 | not reached | 5000 | not reached |
| home | 100 | PHP-FPM | 100 | PHP-FPM |
| api | 100 | PHP-FPM | 100 | PHP-FPM |

Static measures the HTTP entry only. `php` isolates FastCGI + PHP (no WordPress boot). `home`/`api` include WordPress + DB. When FPM CPU is near its 200% (2-core) cap, PHP-FPM is the limiter; when the web entry is near 50% (0.5-core cap), the entry is the limiter. Because k6 shares this host, a high k6 CPU with low server CPU means the load generator ran out of iterations rather than the stack.
