# RCAEval Dataset Inspection Report (RE1-OB & RE2-OB)

- **Total Independent Incident Runs:** 215 (RE1-OB: 125, RE2-OB: 90)
- **Cross-Dataset Duplicate Run Groups:** 0

## RE1-OB Summary
- **Services:** `{"adservice": 25, "cartservice": 25, "checkoutservice": 25, "currencyservice": 25, "productcatalogservice": 25}`
- **Fault Categories:** `{"cpu_overload": 25, "disk_stress": 25, "memory_pressure": 25, "network_delay": 25, "packet_loss": 25}`
- **Sampling Interval (sec):** `{"1.0": 125}`
- **Files per run:** `{"data.csv": 125, "inject_time.txt": 125}`
- **Common columns across all runs:** 25

## RE2-OB Summary
- **Services:** `{"checkoutservice": 18, "currencyservice": 18, "emailservice": 18, "productcatalogservice": 18, "recommendationservice": 18}`
- **Fault Categories:** `{"cpu_overload": 15, "disk_stress": 15, "memory_pressure": 15, "network_delay": 15, "packet_loss": 15, "socket_failure": 15}`
- **Sampling Interval (sec):** `{"1.0": 90}`
- **Files per run (raw multi-GB traces.csv/logs.csv skipped during extraction):** `{"cluster_info.json": 91, "inject_time.txt": 91, "logts.csv": 91, "metrics.csv": 91, "metrics_postprocess.log": 90, "pod-node-1.csv": 90, "pod-node-2.csv": 90, "simple_metrics.csv": 90, "tracets_err.csv": 91, "tracets_lat.csv": 91}`
- **Common columns in `simple_metrics.csv`:** 68

## Schema & Units Observations
- Both RE1-OB (`data.csv`) and RE2-OB (`simple_metrics.csv`) use **1-second Unix epoch timestamps** (`time`) and explicit `inject_time.txt` Unix timestamps.
- CPU (`<service>_cpu`) is percentage utilization; Memory (`<service>_mem`) is in **bytes** (normalized to MB via `/ (1024^2)`).
- Latency (`<service>_latency` in RE1-OB; `<service>_latency-90` / `<service>_latency-50` in RE2-OB) is in **seconds** (normalized to ms via `* 1000.0`).
- Workload (`<service>_load` in RE1-OB; `<service>_workload` in RE2-OB) measures request load per interval.
- RE2-OB additionally includes `<service>_diskio`, `<service>_socket`, detailed `metrics.csv` (cAdvisor/Prometheus container network, blkio, fs, and Istio metrics), `tracets_lat.csv`, `tracets_err.csv`, and `logts.csv`.
- Missing-value check: RE1-OB runs have some missing/sparse service columns depending on fault or cluster state; RE2-OB `simple_metrics.csv` omits `<service>_diskio` for services without diskio series.
