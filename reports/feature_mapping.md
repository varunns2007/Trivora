# SentinelLoop Shared Feature Mapping & Schema

- **Preprocessing Version:** `2.0.0`
- **Rolling Window:** `30s` (min samples: `3`)
- **Baseline Requirement:** `5` pre-inference healthy samples
- **Total Features:** `25`

| # | Feature | Unit | Source Mapping (RE1-OB / RE2-OB / Runtime) |
|---|---|---|---|
| 0 | `cpu_mean` | `percent` | `<svc>_cpu` / `Telemetry.cpu_pct` |
| 1 | `cpu_max` | `percent` | `<svc>_cpu` / `Telemetry.cpu_pct` |
| 2 | `cpu_std` | `percent` | `<svc>_cpu` / `Telemetry.cpu_pct` |
| 3 | `cpu_delta` | `percent` | `<svc>_cpu` / `Telemetry.cpu_pct` |
| 4 | `cpu_ratio` | `ratio` | `<svc>_cpu` / `Telemetry.cpu_pct` |
| 5 | `cpu_zscore` | `mad_units` | `<svc>_cpu` / `Telemetry.cpu_pct` |
| 6 | `mem_mean_mb` | `MB` | `<svc>_mem / 1024^2` / `Telemetry.memory_mb` |
| 7 | `mem_max_mb` | `MB` | `<svc>_mem / 1024^2` / `Telemetry.memory_mb` |
| 8 | `mem_std_mb` | `MB` | `<svc>_mem / 1024^2` / `Telemetry.memory_mb` |
| 9 | `mem_slope_mb_per_s` | `MB/s` | `<svc>_mem / 1024^2` / `Telemetry.memory_mb` |
| 10 | `mem_ratio` | `ratio` | `<svc>_mem / 1024^2` / `Telemetry.memory_mb` |
| 11 | `mem_zscore` | `mad_units` | `<svc>_mem / 1024^2` / `Telemetry.memory_mb` |
| 12 | `latency_mean_ms` | `ms` | `<svc>_latency* * 1000` / `Telemetry.p95_ms` |
| 13 | `latency_max_ms` | `ms` | `<svc>_latency* * 1000` / `Telemetry.p95_ms` |
| 14 | `latency_std_ms` | `ms` | `<svc>_latency* * 1000` / `Telemetry.p95_ms` |
| 15 | `latency_delta_ms` | `ms` | `<svc>_latency* * 1000` / `Telemetry.p95_ms` |
| 16 | `latency_ratio` | `ratio` | `<svc>_latency* * 1000` / `Telemetry.p95_ms` |
| 17 | `latency_zscore` | `mad_units` | `<svc>_latency* * 1000` / `Telemetry.p95_ms` |
| 18 | `rps_mean` | `req/s` | `<svc>_load` or `_workload` / `Telemetry.rps` |
| 19 | `rps_ratio` | `ratio` | `<svc>_load` or `_workload` / `Telemetry.rps` |
| 20 | `rps_delta` | `req/s` | `<svc>_load` or `_workload` / `Telemetry.rps` |
| 21 | `error_rate_mean` | `fraction_0_to_1` | `<svc>_error` (optional, NaN if absent) / `Telemetry.error_rate` |
| 22 | `has_error_rate` | `indicator_0_or_1` | `<svc>_error` (optional, NaN if absent) / `Telemetry.error_rate` |
| 23 | `cpu_to_mem_ratio` | `ratio` | `<svc>_cpu` / `Telemetry.cpu_pct` |
| 24 | `lat_to_rps_ratio` | `ratio` | `<svc>_latency* * 1000` / `Telemetry.p95_ms` |
