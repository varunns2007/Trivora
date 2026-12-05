# SentinelLoop — Shared Numerical Feature Schema

- **Source Implementation:** [training/feature_extraction.py](file:///C:/Users/varun/OneDrive/Desktop/Project%20Sentinel/training/feature_extraction.py)
- **Machine-Readable Contract:** `data/models/feature_schema.json`
- **Detailed Feature Mapping:** `reports/feature_mapping.md`
- **Preprocessing Version:** `2.0.0`
- **Rolling Window:** `30 seconds` (minimum `3` samples at runtime; `10` samples in 1 Hz offline RCAEval preprocessing)
- **Healthy Baseline:** Computed strictly from pre-inference healthy observations (never during active faults)

## Canonical 25 Features
1. CPU (`%`): `cpu_mean`, `cpu_max`, `cpu_std`, `cpu_delta`, `cpu_ratio`, `cpu_zscore`
2. Memory (`MB`): `mem_mean_mb`, `mem_max_mb`, `mem_std_mb`, `mem_slope_mb_per_s`, `mem_ratio`, `mem_zscore`
3. Latency (`ms`): `latency_mean_ms`, `latency_max_ms`, `latency_std_ms`, `latency_delta_ms`, `latency_ratio`, `latency_zscore`
4. Request Rate (`req/s`): `rps_mean`, `rps_ratio`, `rps_delta`
5. Error Rate (`0..1`): `error_rate_mean`, `has_error_rate`
6. Cross-Metric Ratios: `cpu_to_mem_ratio`, `lat_to_rps_ratio`

## Missing-Value Strategy
Unknown measurements are preserved as `NaN` during extraction (never fabricated as zero). `SimpleImputer(strategy="median")` is fit strictly on the training partition inside the scikit-learn `Pipeline`, paired with explicit `has_error_rate` indicator.
