# SentinelLoop — Model Training & Evaluation Guide

## 1. Two Trained ML Models
SentinelLoop uses **exactly two** locally trained scikit-learn ML models:
1. **Isolation Forest (`data/models/isolation_forest.pkl`)**: Unsupervised anomaly detector trained strictly on healthy 30-second rolling windows.
2. **Random Forest Classifier (`data/models/random_forest_rca.pkl`)**: Supervised operational failure classifier over 6 supported RCAEval failure classes (`cpu_overload`, `disk_stress`, `memory_pressure`, `network_delay`, `packet_loss`, `socket_failure`) with tuned abstention (`threshold = 0.85`).

## 2. Dataset Sources
- **RCAEval `RE1-OB.zip`** (125 runs, 5 services × 5 fault types, 1 Hz sampling)
- **RCAEval `RE2-OB.zip`** (90 runs, 5 services × 6 fault types, 1 Hz sampling)
- Archives reside in `datasets/raw/` and are safely extracted to `datasets/extracted/` (Zip Slip traversal checks; multi-GB raw `traces.csv` and `logs.csv` skipped during metric extraction).
- Preprocessed parquet files are written to `datasets/processed/` (`healthy_telemetry.parquet`, `labeled_failures.parquet`, `evaluation_telemetry.parquet`).

## 3. Reproducible Training Command
```powershell
python scripts/train_models.py --re1 datasets/raw/RE1-OB.zip --re2 datasets/raw/RE2-OB.zip
```
For custom CSV/JSON/JSONL datasets:
```powershell
python scripts/train_models.py --dataset path/to/dataset.csv
```

## 4. Measured Held-Out Test Results (Zero Run Leakage, 147 Train / 31 Val / 32 Test Runs)

| Model | Key Metrics | Inference Latency | Artifact |
|---|---|---|---|
| **Isolation Forest** (`n_estimators=200`, `threshold=-0.027398`) | Precision `0.9876`, Recall `0.8783`, F1 `0.9297`, FPR `0.0077`, ROC-AUC `0.9882`, PR-AUC `0.9866` | Avg `7.88 ms`, p95 `11.21 ms` | `data/models/isolation_forest.pkl` |
| **Random Forest** (`n_estimators=200`, `max_depth=16`, `min_samples_leaf=2`, `abstention=0.85`) | Accuracy `0.9779`, Balanced Acc `0.9790`, Macro F1 `0.9769`, Accepted Acc `0.9920` at `83.19%` coverage | Avg `33.75 ms`, p95 `47.58 ms` | `data/models/random_forest_rca.pkl` |

Note: Fresh Git clones exclude binary `.pkl` model artifacts; run the training command above before starting the controller or transfer `data/models/*.pkl` alongside `data/models/*.json`.
