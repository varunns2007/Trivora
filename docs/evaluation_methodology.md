# SentinelLoop — Evaluation Methodology

SentinelLoop separates evaluation into three independent benchmarks so simulated results, ML metrics, and live API measurements are never conflated:

## Benchmark A — Held-Out Numerical ML Evaluation (`reports/*_evaluation.json`)
- **Split Policy:** Group-aware 70% train (`147` runs) / 15% validation (`31` runs) / 15% test (`32` runs) by independent `run_id` (`training/split_datasets.py`), excluding startup (`60s`) and fault transition (`±15s`) windows.
- **Isolation Forest:** Trained exclusively on healthy training windows; threshold tuned on validation (`healthy + abnormal`); evaluated on frozen test windows for precision, recall, F1, FPR, FNR, ROC-AUC, PR-AUC, confusion matrix, and inference latency.
- **Random Forest:** Trained on labeled failure windows; tuned on validation for macro F1; abstention threshold (`0.85`) evaluated via coverage vs accepted accuracy.

## Benchmark B — Memory Architecture Comparison (`benchmarks/runner.py`)
- Compares `llm_first` vs `memory_adaptive` across identical controlled faults, detector, policy, and verifier with separate SQLite databases.
- Explicitly tags whether Gemini calls used simulated latency (`simulated_gemini: true`) or live Gemini API (`simulated_gemini: false`).

## Benchmark C — Adaption Knowledge Contribution (`backend/intelligence/adaption/evaluation.py`)
- Validates curated/adapted records via `KnowledgeValidator` (`reports/adaption_evaluation.json`).
- Compares Gemini RCA with incident evidence alone vs incident evidence + reviewed Adaption advisory knowledge using identical `EvidenceValidator` checks.
