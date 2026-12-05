# SentinelLoop — Live ML Domain Audit & Optimization Report

- **Generated:** 2026-12-06
- **Infrastructure Mode:** `docker` (`sentinelloop-gateway`, `sentinelloop-orders`, `sentinelloop-inventory`, `sentinelloop-controller`, `sentinelloop-dashboard`)
- **Active ML Models:** Strictly two scikit-learn models (`isolation_forest`, `random_forest_rca`); deterministic specialists, Gemini circuit-breaker, and Adaption advisory store (`57` approved `adaption_cloud` entries) preserved.

---

## Phase 1 — Baseline Preservation & Security Audit

Original RCAEval artifacts were backed up untouched to `backups/models_rcaeval_baseline/` prior to any modification:

| Artifact | Original SHA-256 | Final Promoted SHA-256 |
|---|---|---|
| `feature_schema.json` | `7A9912DF833484C2D3436955CF4B9E154DEF8F15CC5D01281D443CC9C664A8A1` | `7A9912DF833484C2D3436955CF4B9E154DEF8F15CC5D01281D443CC9C664A8A1` (unchanged) |
| `isolation_forest.pkl` | `99DB14499C85397D3D46A98F66A7DC783FBB1A044E8B0007FB6363760F316BF7` | `8DEA5C6236D4245C5EB7B48B7CE956A2168ADEB42CD435AF8B4F7782C26B69DF` |
| `isolation_forest_metadata.json` | `543B7CD8CCA200A7CD3FA30D745FB65CDC9434AAD1EB2C014BBD10C3D69564B5` | `6E793DF02CAED74F16EF23E1F49322BCB14AC983B8430FD60EA276BF6A5E7F4C` |
| `random_forest_rca.pkl` | `D42FEC152D91840C13BAA281A897DCC9B8A2B1E4C7238598E7CF4CD9D429F75B` | `0619AD772A12B1AF35E6898F0DCA740575BA5EBB2829C8260254A241C7D8C387` |
| `random_forest_metadata.json` | `1394AF0AE855FF7B054E441B9ECB992840E1AB2AB486F45A12F3CB9FA7A9D363` | `A800B9880BCDD6E50203A6AB401A7F0DEF948FB8B71D548BD0F593F2E3081C39` |

- `.gitignore` excludes `.env`, `*.pem`, `*.key`, `data/*` (except `data/models/*.json`), `datasets/raw/`, `datasets/extracted/`, `datasets/processed/`, `datasets/docker_live/`, and `backups/`. `git ls-files` confirmed no secrets tracked (only `.env.example`).
- Persistent `/data/sentinel.db` volume and Adaption `57`-entry `adapted_knowledge.jsonl` were preserved across all experiments.

---

## Phase 2 — 25-Feature Compatibility Audit (RCAEval vs Live Docker)

1. **CPU & Healthcheck Jitter Shift:** RCAEval healthy `cpu_mean` median is `4.14%` (`cpu_ratio p95 = 1.30`, `cpu_zscore p95 = 2.58`), whereas idle FastAPI Docker containers sit around `0.3%–0.8%` with periodic ~4–6% healthcheck/GC ticks (`cpu_ratio = 2.84`, `cpu_zscore = 3.62`).
2. **Error Rate Indicator Shift (`has_error_rate`):** 97% of RCAEval windows lack `error_rate` (`has_error_rate = 0.0`, `error_rate_mean = NaN`), whereas Docker runtime always populates `error_rate` (`has_error_rate = 1.0`), shifting Isolation Forest scores ~`-0.03` more negative on all live Docker containers.
3. **Throughput & Absolute Memory Bias:** RCAEval healthy `rps_mean` median is `67.43 req/s` vs `2.0 req/s` in SentinelLoop Docker, and RCAEval Random Forest top importances (`cpu_max`, `mem_max_mb`, `mem_mean_mb`, `cpu_mean`) relied heavily on Online Boutique Kubernetes pod scales (where `memory_pressure` also pegged CPU at `84%`). In Docker, genuine dirty-page memory leaks raise `mem_mean_mb` (`~231 MB`, `4.41x`, `+2.82 MB/s` slope) without high CPU (`~1.9%`).
4. **Healthy Baseline Pollution Fix ([telemetry.py](file:///C:/Users/varun/OneDrive/Desktop/Project%20Sentinel/backend/telemetry.py)):** `TelemetryNormalizer.normalize` previously admitted slow-rising memory leaks and pure CPU saturation into `_healthy_mem` / `_healthy_cpu` because it only gated on `error_rate <= 0.05` and `p95_ms <= 350.0`. Added warm-up resource deviation guards (`cpu_pct <= max(med*2.5, med+10)`, `memory_mb <= max(med*1.4, med+15)`, `p95_ms <= max(med*3.0, 350)`).
5. **Reproducible Fault Modes Added ([app.py](file:///C:/Users/varun/OneDrive/Desktop/Project%20Sentinel/app.py), [schemas.py](file:///C:/Users/varun/OneDrive/Desktop/Project%20Sentinel/backend/schemas.py)):** Added GIL-free `pbkdf2_hmac` `cpu_overload` (~71% container CPU), dirty non-CoW `memory_leak` (~231 MB), and genuine TCP `ECONNREFUSED` `socket_failure`, plus sample cleanup on `clear`.

---

## Phase 3 — Genuine Docker Telemetry Dataset

Collected via [collect_docker_telemetry.py](file:///C:/Users/varun/OneDrive/Desktop/Project%20Sentinel/training/collect_docker_telemetry.py) (`2.0s` polling, `12s` pre-fault baseline + `48s` observation, bounded fault TTLs, cleanup & recovery checks between every run):

- **20 Independent Runs (`orders` and `inventory` alternating):** `600` raw samples -> `60` 30-second rolling windows (`30 train` / `15 val` / `15 test`, strictly run-grouped with zero leakage).
- **Balanced Class Coverage (`12` windows each):** `healthy`, `cpu_overload`, `memory_pressure`, `network_delay`, `socket_failure`.
- **Excluded Classes:** `disk_stress` and `packet_loss` were excluded rather than fabricated because standard Docker containers run without `NET_ADMIN`/`tc` and the SentinelLoop `Telemetry` schema contains no block-I/O or packet-loss counters.

---

## Phase 4 — Isolation Forest Evaluation & Recalibration

| Evaluator | Dataset Split | Precision | Recall | F1 | FPR | ROC AUC | Decision |
|---|---|---|---|---|---|---|---|
| Original IF (`th=-0.0274`) | Docker `val+test` (30w) | 0.8750 | 0.8750 | 0.8750 | **0.5000** (`3/6` FP) | 0.8542 | Establish need |
| Original IF (`th=-0.0274`) | Docker `test` (15w) | 0.8000 | 1.0000 | 0.8889 | **1.0000** (`3/3` FP) | 0.9167 | High healthy FPR |
| Hybrid IF (`th=-0.0102`) | Docker `val+test` (30w) | **1.0000** | 0.7917 | 0.8837 | **0.0000** (`0/6` FP) | 0.8542 | **Promoted** |
| Hybrid IF (`th=-0.0102`) | Docker `test` (15w) | **1.0000** | 0.8333 | **0.9091** | **0.0000** (`0/3` FP) | 0.8611 | **Promoted** |
| Hybrid IF (`th=-0.0102`) | RCAEval `test` (1100w) | **0.9880** | **0.9115** | **0.9482** | 0.0077 (`5/648`) | 0.9866 | Improved vs `0.9297` |

- **Detection Latency:** Median **`2.01s`** (`mean = 2.59s`, `max = 6.05s`) across detected fault runs (`100%` detection on `cpu_overload`, `memory_pressure`, `network_delay`; pure HTTP error-rate `socket_failure` is cleanly handled by `StatisticalAnomalyDetector`).

---

## Phase 5 — Random Forest Optimization & Promotion

Abstention threshold remained strictly fixed at **`0.85`** (never lowered to force classifications). Candidate trained on RCAEval `train` + weighted Docker `train` (`docker_weight=15.0`, `n_estimators=250`, `max_depth=14`, `min_samples_leaf=2`, `class_weight="balanced_subsample"`, `n_jobs=1`), selected on `val` splits:

| Model | Split (Threshold = 0.85) | Raw Acc | Macro F1 | Abstention Coverage | Accepted Accuracy | Avg / p95 Latency |
|---|---|---|---|---|---|---|
| Original RF | Docker `test` (12 fault w) | 0.2500 | 0.2500 | 0.0000 (`0/12`) | N/A (`0/0`) | 33.1 / 54.2 ms |
| **Promoted Hybrid RF** | Docker `test` (12 fault w) | **1.0000** | **1.0000** | **0.5833 (`7/12`)** | **1.0000 (`7/7`)** | **7.43 / 7.94 ms** |
| Original RF | Docker `val+test` (24w) | 0.3750 | 0.4167 | 0.0000 (`0/24`) | N/A | 31.6 / 42.8 ms |
| **Promoted Hybrid RF** | Docker `val+test` (24w) | **1.0000** | **1.0000** | **0.5833 (`14/24`)** | **1.0000 (`14/14`)** | **8.30 / 10.41 ms** |
| Original RF | RCAEval `test` (452w) | 0.9779 | 0.9769 | 0.8319 (`376/452`) | 0.9920 | 33.2 / 46.4 ms |
| **Promoted Hybrid RF** | RCAEval `test` (452w) | **0.9823** | **0.9829** | 0.8053 (`364/452`) | **0.9945 (`362/364`)** | 35.3 / 42.1 ms |

- **Promotion Decision:** Promoted hybrid `isolation_forest.pkl` and `random_forest_rca.pkl` to `data/models/`. Both retain full RCAEval 6-class accuracy (`0.9829` macro F1) while achieving `0.0%` Docker healthy FPR (`IF`) and `100%` Docker accepted accuracy at `58.3%` coverage (`threshold=0.85`, `RF`). Unclassified/low-confidence Docker edge windows still safely abstain to Gemini/fallback/escalation, and Random Forest suggestions always traverse `SafetyPolicy`, `EvidenceValidator`, and `IndependentVerifier`.
