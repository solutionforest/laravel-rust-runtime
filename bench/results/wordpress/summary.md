# WordPress: Nginx+FPM (W-A) vs Rust+FastCGI+FPM (W-B)

Both stacks use `wordpress:6.8.3-php8.3-fpm`, the same FPM pool (`pm.max_children=8`), the same OPcache settings, 2.5 CPU / 1.28 GiB web tier, 8 web workers, an isolated MySQL 8.4 and their own volumes. Only the HTTP entry differs: Nginx vs Rust. Data: 200 posts, 5 comments each, 20 categories, pretty permalinks. No page-cache plugin. Run one stack at a time.

## static

| rate/s | W-A p50/p95/p99 | W-A rps | W-A err% | W-A drop | W-B p50/p95/p99 | W-B rps | W-B err% | W-B drop |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 0.9/1.2/1.9 | 10.1 | 0.00 | 0 | 0.9/1.4/1.5 | 10.0 | 0.00 | 0 |
| 50 | 0.7/1.0/2.1 | 50.0 | 0.00 | 0 | 0.7/1.1/2.2 | 50.1 | 0.00 | 0 |
| 100 | 0.6/0.9/2.5 | 100.0 | 0.00 | 0 | 0.6/0.9/1.9 | 100.0 | 0.00 | 0 |
| 200 | 0.5/0.8/1.3 | 200.0 | 0.00 | 0 | 0.5/0.9/2.6 | 200.1 | 0.00 | 0 |

### Resources (peaks during each rate)

| rate/s | W-A nginx CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-B Rust CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 0.3% / 10.6 MiB | 0.0% / 46.2 MiB | 4.7% / 459.9 MiB | 2.0% / 3.1 MiB | 1.9% / 42.9 MiB | 4.2% / 471.4 MiB |
| 50 | 2.5% / 11.7 MiB | 0.0% / 46.2 MiB | 4.1% / 460.2 MiB | 2.4% / 4.2 MiB | 0.8% / 43.0 MiB | 0.5% / 465.8 MiB |
| 100 | 3.5% / 10.8 MiB | 2.9% / 46.6 MiB | 3.7% / 460.6 MiB | 4.2% / 3.6 MiB | 1.9% / 42.5 MiB | 0.5% / 465.6 MiB |
| 200 | 4.0% / 11.3 MiB | 1.8% / 46.6 MiB | 4.3% / 460.1 MiB | 5.8% / 4.5 MiB | 1.7% / 47.8 MiB | 3.4% / 465.7 MiB |

## home

| rate/s | W-A p50/p95/p99 | W-A rps | W-A err% | W-A drop | W-B p50/p95/p99 | W-B rps | W-B err% | W-B drop |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 24.3/32.3/36.8 | 10.1 | 0.00 | 0 | 24.9/34.5/36.7 | 10.1 | 0.00 | 0 |
| 50 | 23.3/26.8/30.1 | 50.0 | 0.00 | 0 | 22.4/24.7/26.0 | 50.0 | 0.00 | 0 |
| 100 | 22.2/28.9/36.7 | 99.9 | 0.00 | 0 | 22.2/26.7/32.5 | 99.9 | 0.00 | 0 |
| 200 | 3264.0/6257.0/6295.8 | 96.3 | 0.00 | 642 | 3038.1/6164.9/6392.6 | 98.2 | 0.00 | 601 |

### Resources (peaks during each rate)

| rate/s | W-A nginx CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-B Rust CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 1.6% / 10.6 MiB | 26.8% / 53.3 MiB | 4.4% / 460.4 MiB | 1.7% / 3.5 MiB | 25.7% / 60.9 MiB | 4.6% / 465.0 MiB |
| 50 | 2.4% / 10.9 MiB | 114.0% / 60.3 MiB | 14.3% / 460.9 MiB | 2.3% / 3.1 MiB | 105.2% / 68.3 MiB | 11.2% / 464.7 MiB |
| 100 | 3.5% / 10.8 MiB | 214.8% / 67.8 MiB | 17.6% / 461.9 MiB | 3.2% / 3.1 MiB | 207.4% / 75.2 MiB | 17.0% / 465.9 MiB |
| 200 | 4.3% / 18.6 MiB | 215.4% / 97.5 MiB | 21.1% / 467.5 MiB | 4.4% / 27.6 MiB | 212.5% / 109.1 MiB | 21.7% / 470.4 MiB |

## post

| rate/s | W-A p50/p95/p99 | W-A rps | W-A err% | W-A drop | W-B p50/p95/p99 | W-B rps | W-B err% | W-B drop |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 25.8/33.1/36.7 | 10.1 | 0.00 | 0 | 26.4/36.4/38.2 | 10.1 | 0.00 | 0 |
| 50 | 24.5/27.5/29.4 | 50.0 | 0.00 | 0 | 25.3/29.2/34.8 | 49.9 | 0.00 | 0 |
| 100 | 439.0/631.1/682.8 | 91.6 | 0.00 | 45 | 475.3/731.8/775.1 | 90.0 | 0.00 | 53 |
| 200 | 3436.5/6276.7/6352.8 | 94.2 | 0.00 | 675 | 3643.5/6981.4/7002.5 | 88.6 | 0.00 | 722 |

### Resources (peaks during each rate)

| rate/s | W-A nginx CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-B Rust CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 1.7% / 16.6 MiB | 28.3% / 59.6 MiB | 5.2% / 467.8 MiB | 1.6% / 27.4 MiB | 26.1% / 72.1 MiB | 5.0% / 471.1 MiB |
| 50 | 1.8% / 16.7 MiB | 116.3% / 59.5 MiB | 12.5% / 467.9 MiB | 3.0% / 27.0 MiB | 117.4% / 72.0 MiB | 15.3% / 472.5 MiB |
| 100 | 2.5% / 16.4 MiB | 210.9% / 97.4 MiB | 22.2% / 468.4 MiB | 2.6% / 26.7 MiB | 214.0% / 96.4 MiB | 23.6% / 473.0 MiB |
| 200 | 2.5% / 19.4 MiB | 211.3% / 97.5 MiB | 21.4% / 469.5 MiB | 4.0% / 26.9 MiB | 209.0% / 97.0 MiB | 23.1% / 474.6 MiB |

## api

| rate/s | W-A p50/p95/p99 | W-A rps | W-A err% | W-A drop | W-B p50/p95/p99 | W-B rps | W-B err% | W-B drop |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 26.7/34.4/36.7 | 10.1 | 0.00 | 0 | 26.9/34.5/36.3 | 10.1 | 0.00 | 0 |
| 50 | 13.8/15.5/17.6 | 50.0 | 0.00 | 0 | 15.2/18.3/19.8 | 50.0 | 0.00 | 0 |
| 100 | 14.7/17.9/20.8 | 100.0 | 0.00 | 0 | 15.6/18.4/20.3 | 99.9 | 0.00 | 0 |
| 200 | 764.0/1415.8/1495.4 | 162.4 | 0.00 | 210 | 927.3/1640.5/1706.6 | 157.9 | 0.00 | 242 |

### Resources (peaks during each rate)

| rate/s | W-A nginx CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-B Rust CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 2.1% / 16.9 MiB | 26.2% / 59.6 MiB | 3.6% / 468.6 MiB | 0.4% / 27.8 MiB | 24.8% / 59.3 MiB | 4.1% / 473.8 MiB |
| 50 | 2.3% / 17.1 MiB | 66.0% / 59.6 MiB | 9.9% / 468.5 MiB | 1.7% / 28.2 MiB | 69.5% / 59.0 MiB | 11.5% / 473.1 MiB |
| 100 | 2.9% / 16.9 MiB | 140.1% / 59.7 MiB | 19.2% / 468.5 MiB | 3.1% / 28.1 MiB | 139.5% / 59.1 MiB | 21.8% / 473.3 MiB |
| 200 | 4.1% / 18.6 MiB | 210.9% / 95.5 MiB | 23.8% / 468.5 MiB | 4.5% / 26.7 MiB | 214.4% / 94.6 MiB | 27.6% / 475.4 MiB |

## search

| rate/s | W-A p50/p95/p99 | W-A rps | W-A err% | W-A drop | W-B p50/p95/p99 | W-B rps | W-B err% | W-B drop |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 25.0/34.8/35.3 | 10.1 | 0.00 | 0 | 28.0/36.3/38.3 | 10.1 | 0.00 | 0 |
| 50 | 22.6/25.2/27.6 | 50.0 | 0.00 | 0 | 25.4/28.4/30.6 | 50.0 | 0.00 | 0 |
| 100 | 219.4/344.0/367.5 | 95.9 | 0.00 | 17 | 331.7/595.7/708.4 | 91.4 | 0.00 | 40 |
| 200 | 3379.5/6315.1/6381.4 | 94.7 | 0.00 | 667 | 3933.1/6999.0/7151.5 | 85.1 | 0.00 | 800 |

### Resources (peaks during each rate)

| rate/s | W-A nginx CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-B Rust CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 1.4% / 16.4 MiB | 26.5% / 61.3 MiB | 5.3% / 469.6 MiB | 0.4% / 25.5 MiB | 27.1% / 58.2 MiB | 5.7% / 476.2 MiB |
| 50 | 2.1% / 16.5 MiB | 109.1% / 61.6 MiB | 13.1% / 470.1 MiB | 2.5% / 26.1 MiB | 114.3% / 58.4 MiB | 15.1% / 476.0 MiB |
| 100 | 2.0% / 16.9 MiB | 211.9% / 97.9 MiB | 23.9% / 471.4 MiB | 3.5% / 26.9 MiB | 214.3% / 95.0 MiB | 26.2% / 476.0 MiB |
| 200 | 3.5% / 19.1 MiB | 211.4% / 97.5 MiB | 23.9% / 473.1 MiB | 3.0% / 27.8 MiB | 214.1% / 96.0 MiB | 26.9% / 476.0 MiB |

## admin

| rate/s | W-A p50/p95/p99 | W-A rps | W-A err% | W-A drop | W-B p50/p95/p99 | W-B rps | W-B err% | W-B drop |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 40.8/45.5/64.7 | 5.1 | 0.00 | 0 | 41.9/51.0/71.2 | 5.1 | 0.00 | 0 |
| 10 | 28.1/33.8/36.3 | 10.1 | 0.00 | 0 | 26.2/33.2/37.1 | 10.0 | 0.00 | 0 |
| 20 | 18.6/19.9/21.8 | 19.9 | 0.00 | 0 | 20.0/21.6/23.4 | 20.0 | 0.00 | 0 |

### Resources (peaks during each rate)

| rate/s | W-A nginx CPU/RAM | W-A FPM CPU/RAM | W-A MySQL CPU/RAM | W-B Rust CPU/RAM | W-B FPM CPU/RAM | W-B MySQL CPU/RAM |
|---:|---:|---:|---:|---:|---:|---:|
| 5 | 2.0% / 17.2 MiB | 18.7% / 64.7 MiB | 4.7% / 478.6 MiB | 0.5% / 26.3 MiB | 17.9% / 67.8 MiB | 5.3% / 479.1 MiB |
| 10 | 2.6% / 16.8 MiB | 26.4% / 62.7 MiB | 4.7% / 479.6 MiB | 1.7% / 26.6 MiB | 25.9% / 68.1 MiB | 6.3% / 479.5 MiB |
| 20 | 2.7% / 16.9 MiB | 36.0% / 62.8 MiB | 6.8% / 480.1 MiB | 2.1% / 26.5 MiB | 35.0% / 68.2 MiB | 7.8% / 480.2 MiB |

## Interpretation

- **static**: W-A saturates at `not reached`; W-B at `not reached`.
- **home**: W-A saturates at `200.0`; W-B at `200.0`.
- **post**: W-A saturates at `100.0`; W-B at `100.0`.
- **api**: W-A saturates at `200.0`; W-B at `200.0`.
- **search**: W-A saturates at `100.0`; W-B at `100.0`.
- **admin**: W-A saturates at `not reached`; W-B at `not reached`.

Each WordPress request bootstraps WordPress, so the warm-Laravel advantage does not apply. Compare W-A and W-B at the same rate: the delta is the HTTP entry overhead (Nginx vs Rust), while FPM CPU shows the PHP/WordPress share. Static CSS bypasses PHP in both stacks (Nginx static vs Rust static), so it isolates the server path.
