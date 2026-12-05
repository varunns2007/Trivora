# SentinelLoop — Initial Engineering Audit

**Repository:** `C:\Users\varun\OneDrive\Desktop\Project Sentinel`  
**Remote:** `https://github.com/sathur791/Trivora-Vireon`  
**Baseline Commit:** `472a8c8`  
**Audit Branch:** `feat/final-ml-adaption-audit`  
**Audit Date:** 2026-12-05

---

## 1. Baseline Verification Status

| Check | Result | Notes |
|---|---|---|
| `git status -s` | Clean | No uncommitted user modifications on `472a8c8` |
| `python -m pytest -q` | 25 passed, 1 skipped | `test_docker_compose_config_valid` skipped (Docker CLI not installed on Windows host) |
| `npm run build` (`frontend/`) | Passed (0 errors) | Built `dist/` via `tsc -b && vite build` |
| Live `.env` keys | `GEMINI_API_KEY` set (`gemini-3.5-flash-lite`); `ADAPTION_API_KEY` unset; `ADAPTION_ENABLED=false` | Secrets excluded from logs and Git via `.gitignore` |
| Installed SDKs | `scikit-learn 1.6.1`, `pandas 2.3.3`, `pyarrow 23.0.1`, `adaption 0.20.0`, `google-genai 1.5.0` | Ready for ML training and Adaption integration |

---

## 2. Audit Findings

### Critical

1. **Random Forest predicts ungrounded recovery actions without RCAEval training or abstention calibration**
   - **Files:** `backend/intelligence/specialists/random_forest_rca.py`, `scripts/train_models.py`
   - **Issue:** The prototype `RandomForestRCASpecialist` maps `root_cause` directly to `action_type`/`target_version` via `label_action_map` without actual RCAEval incident-run training, lacks a unified feature schema (`feature_schema.json`), and lacks a tuned abstention threshold (`>= 0.85`). RCAEval records fault injections, not verified recovery actions.
   - **Proposed Correction:** Restrict Random Forest to classifying supported operational failure categories (`cpu_overload`, `memory_pressure`, `disk_stress`, `network_delay`, `packet_loss`, `socket_failure` as supported by inspected ground truth), add abstention + out-of-distribution/evidence checks, and map accepted classes to reviewed runbooks in `ModelRouter`.
   - **Regression Risk:** Low — unit tests in `tests/unit/test_detector_and_routing.py` must be updated for failure-category classification + abstention.

2. **Missing shared feature schema and dataset-leakage-free preprocessing pipeline**
   - **Files:** `backend/intelligence/specialists/isolation_forest.py`, `backend/intelligence/specialists/random_forest_rca.py`, `scripts/train_models.py`
   - **Issue:** Isolation Forest and Random Forest use separate ad-hoc feature extraction functions with zero-filled defaults when metrics are missing, and `scripts/train_models.py` lacks RCAEval `RE1-OB` / `RE2-OB` parsing, incident-run group splitting (70/15/15), and runtime feature-compatibility validation.
   - **Proposed Correction:** Implement shared `training/feature_extraction.py`, `training/preprocess.py`, `training/split_datasets.py`, and `data/models/feature_schema.json` using identical window semantics and explicit missing-value handling.
   - **Regression Risk:** Low — preserves frozen Contract A (`Telemetry`) and Contract B (`Incident`/`Plan`).

### High Priority

3. **Unnecessary third trained ML model (`LinearRegression` trend predictor) active in runtime**
   - **Files:** `backend/intelligence/specialists/trend_predictor.py`, `backend/detector.py`, `backend/router.py`, `backend/main.py`, `docs/architecture.md`, `tests/unit/test_detector_and_routing.py`
   - **Issue:** `ResourceTrendPredictor` uses scikit-learn `LinearRegression` and is registered in `ModelRegistry` and executed inside `IncidentDetector`. Project specification permits **exactly two** trained ML models (Isolation Forest + Random Forest).
   - **Proposed Correction:** Remove `trend_predictor` from `ModelRegistry`, `ModelRouter`, `IncidentDetector`, active documentation, and dashboard listings; remove `backend/intelligence/specialists/trend_predictor.py` and its unit test.
   - **Regression Risk:** Low — `IncidentDetector` continues operating via Model A (statistical MAD), hard health probes, Model B (Isolation Forest), and Model D (NetworkX dependency graph).

4. **Adaption AI Labs integration is an empty stub**
   - **Files:** `backend/intelligence/providers/adaption_interface.py`, `.env.example`
   - **Issue:** `AdaptionProvider.is_available()` hardcodes `False`, and no dataset builder, SDK client (`adaption 0.20.0`), knowledge validator, knowledge store, or L3 feedback exporter exists.
   - **Proposed Correction:** Implement `backend/intelligence/adaption/` (`client.py`, `dataset_builder.py`, `adaptation_runner.py`, `knowledge_validator.py`, `knowledge_store.py`, `feedback_exporter.py`, `evaluation.py`) and connect reviewed Adaption knowledge to Gemini context retrieval without allowing unverified knowledge into L1 operational memory.
   - **Regression Risk:** Low — remains safely disabled (`ADAPTION_ENABLED=false`) until `ADAPTION_API_KEY` is provided and authorized.

5. **Benchmark runner conflates simulated Gemini latency with measured evaluation**
   - **Files:** `benchmarks/runner.py`, `frontend/src/pages/PerformanceAnalytics.tsx`
   - **Issue:** `benchmarks/runner.py` simulates Gemini latency (`await asyncio.sleep(0.18)`) inside `run_controlled_benchmark` without explicitly labeling simulated vs real API measurements or separating Benchmark A (ML metrics), Benchmark B (memory architecture), and Benchmark C (Adaption contribution).
   - **Proposed Correction:** Explicitly label simulated vs live API mode and implement separated Benchmark A, B, and C reporting.
   - **Regression Risk:** Low — backward-compatible with existing `/api/benchmarks` payload.

### Medium Priority

6. **`ModelRouter` does not enforce abstention/conflict escalation before Gemini or inject reviewed Adaption knowledge**
   - **Files:** `backend/router.py`, `backend/intelligence/providers/gemini.py`
   - **Issue:** `ModelRouter` lacks explicit abstention handling, evidence conflict rejection, and Adaption advisory context injection for Gemini.
   - **Proposed Correction:** Update `ModelRouter` to follow Stages A–F cleanly (L1/L2 memory → Random Forest + reviewed runbook → Gemini with Adaption advisory examples + RF uncertainty → deterministic fallback) while keeping `EvidenceValidator` and `SafetyPolicy` authoritative.
   - **Regression Risk:** Medium — requires careful regression coverage across `test_workflow_and_api.py`.

7. **Dashboard `AIIntelligence.tsx` lacks dedicated Isolation Forest / Random Forest metrics and Adaption AI panel**
   - **Files:** `frontend/src/pages/AIIntelligence.tsx`, `backend/main.py`
   - **Issue:** UI displays generic model cards including Linear Regression and lacks evaluation metrics, abstention state, and Adaption AI controls/status.
   - **Proposed Correction:** Update `AIIntelligence.tsx` and `/api/models` + `/api/adaption/*` endpoints to show the two trained ML cards, Gemini external provider, deterministic algorithms, and Adaption AI panel.
   - **Regression Risk:** Low.

8. **Missing ML/Adaption dependency pins in `requirements.txt` and `.env.example` vars**
   - **Files:** `requirements.txt`, `.env.example`
   - **Issue:** `pandas`, `pyarrow`, `joblib`, and `adaption` are installed locally but missing from `requirements.txt`; `ADAPTION_API_KEY` and `ADAPTION_MAX_ROWS=100` are missing from `.env.example`.
   - **Proposed Correction:** Pin all verified versions in `requirements.txt` and document env vars in `.env.example`.
   - **Regression Risk:** None.

### Optional Improvement

9. **Artifact persistence via `joblib` and metadata JSON sidecars**
   - **Files:** `backend/intelligence/specialists/isolation_forest.py`, `backend/intelligence/specialists/random_forest_rca.py`
   - **Proposed Correction:** Persist models with `joblib` (preserving compatibility) alongside `isolation_forest_metadata.json`, `random_forest_metadata.json`, and `feature_schema.json`.
   - **Regression Risk:** Low.
