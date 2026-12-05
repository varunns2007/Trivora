# SentinelLoop — Final Engineering Audit

**Repository:** `C:\Users\varun\OneDrive\Desktop\Project Sentinel`  
**Remote:** `https://github.com/sathur791/Trivora-Vireon`  
**Baseline Commit:** `472a8c8`  
**Audit Branch:** `feat/final-ml-adaption-audit`  
**Date:** 2026-12-06

---

## 1. Architectural Corrections Completed

1. **Enforced Exactly Two Trained ML Models:**
   - Removed `backend/intelligence/specialists/trend_predictor.py` (`LinearRegression`) from `IncidentDetector`, `ModelRegistry`, `ModelRouter`, tests, UI, and documentation.
   - Trained and validated **Isolation Forest** (`data/models/isolation_forest.pkl`) and **Random Forest Classifier** (`data/models/random_forest_rca.pkl`) strictly on RCAEval `RE1-OB` + `RE2-OB` data.
2. **Eliminated Data Leakage & Action Hallucination:**
   - Replaced ad-hoc ungrounded action mapping with supervised classification over 6 ground-truth RCAEval failure categories (`cpu_overload`, `disk_stress`, `memory_pressure`, `network_delay`, `packet_loss`, `socket_failure`) + tuned abstention (`0.85`) + evidence contradiction checks + reviewed runbook mapping in `ModelRouter`.
   - Split windows strictly by independent `run_id` (`147` train / `31` val / `32` test runs) with startup (`60s`) and transition (`±15s`) exclusions, pre-inference healthy baselines, and training-only `SimpleImputer` fitting.
3. **Unified Feature Extraction Across Training and Runtime:**
   - Implemented single 25-feature pipeline in `training/feature_extraction.py` (`data/models/feature_schema.json`, `reports/feature_mapping.md`).
   - Extended `app.py` to collect actual OS process `cpu_pct` and `memory_mb` (Linux & Windows `K32GetProcessMemoryInfo`) without fabricating missing measurements.
4. **Implemented Adaption AI Labs Integration (`adaption==0.20.0`):**
   - Built `backend/intelligence/adaption/` (`client.py`, `dataset_builder.py`, `adaptation_runner.py`, `knowledge_validator.py`, `knowledge_store.py`, `feedback_exporter.py`, `evaluation.py`) and updated `AdaptionProvider`.
   - Enforced `ADAPTION_ENABLED=false` default, `ADAPTION_MAX_ROWS=100`, explicit `approved=true` gate on paid runs, untrusted-data validation rejecting unsafe/fabricated entries, and sanitized L3 feedback export.
5. **Upgraded Dashboard & Benchmark Separation:**
   - Updated `AIIntelligence.tsx` to display the 2 trained ML model cards with held-out metrics, Gemini as external provider, deterministic algorithms separately, and the Adaption AI panel.
   - Separated Benchmark A (ML held-out), Benchmark B (memory simulation vs live API explicitly labeled), and Benchmark C (Adaption knowledge evaluation) in `PerformanceAnalytics.tsx` and `/api/benchmarks`.

---

## 2. Security & Safety Audit Summary

| Control | Verification |
|---|---|
| `.env` & Secrets | `.env` excluded by `.gitignore`; API keys never logged or returned to frontend |
| Zip Slip Extraction | `safe_extract_zip()` blocks `..`, absolute paths, and symlink/root escapes (unit tested) |
| Service & Action Allowlists | `SafetyPolicy` & `EvidenceValidator` block arbitrary actions, non-`v1` rollbacks, and `scale` |
| Human Rollback Gate | `rollback` always enters `AWAITING_APPROVAL` (120s TTL, bound to `attempt_id`, token-authenticated) |
| Execution Limits | Max 2 attempts/incident, 30s per-service cooldown, per-service async lock, no repeated identical action |
| Independent Verification | Requires 6/6 fresh `/work` probes with `p95 <= 400ms`, service health `up`, and target version match |
| Controller Restart Safety | Interrupted `EXECUTING`/`VERIFYING` attempts marked `INTERRUPTED` -> `ESCALATED` without blind replay |
| Paid Adaption Gate | `run_adaptation()` and `POST /api/adaption/run` reject unapproved calls (`403` / `PermissionError`) |

---

## 3. Remaining Known Gaps / Blockers

- **Docker Host Unavailable on Local Windows Machine:** `test_docker_compose_config_valid` skipped; real container stop/start/rollback requires running `compose.yaml` on a Docker host or Ubuntu EC2 VM.
- **Live Adaption Cloud Execution:** `ADAPTION_API_KEY` is unset (`ADAPTION_ENABLED=false`); SDK upload/run/download verified via mock SDK unit tests, while live Adaption cloud run awaits credentials and explicit user approval.
- **Gemini Free-Tier Daily Quota:** Live `gemini-3.5-flash-lite` integration succeeded earlier (`481` tokens, `4825.19 ms`), then encountered Google's 500 req/day free-tier `429 RESOURCE_EXHAUSTED` during Benchmark C live probing; fallback worked safely without stalling.
- **Domain Mismatch:** RCAEval-trained models abstain cleanly on custom `app.py` telemetry (`confidence=0.30 < 0.85`), deferring to deterministic specialists and Gemini RCA.
