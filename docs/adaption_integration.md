# SentinelLoop — Adaption AI Labs Integration Guide

## 1. Operational Purpose
SentinelLoop integrates **Adaption AI Labs** (`adaption==0.20.0`) strictly for **Adaptive Data** preparation, deduplication, prompt rephrasing, preference example preparation, knowledge evaluation, and sanitized L3 feedback export. Adaption does **not** introduce a third trained inference model and does **not** bypass `SafetyPolicy` or `IndependentVerifier`.

## 2. Configuration
Set in `.env` (disabled by default):
```env
ADAPTION_API_KEY=
ADAPTION_ENABLED=false
ADAPTION_MAX_ROWS=100
```

## 3. Dataset Workflow (`datasets/adaption/`)
Generated strictly from the **training partition** (`147` runs; held-out `31` validation and `32` test runs are excluded):
- `incident_reasoning.csv` (`96` observed RCAEval training rows across all 6 fault categories, `record_origin=observed_rcaeval_train`)
- `context_validation.csv` (`7` curated context/version/dependency mismatch safety cases)
- `recovery_preferences.csv` (`4` curated preferred-vs-rejected runbook guidance pairs)
- `provenance.json` (hashes and partition provenance)

## 4. Safety, Approval & Validation Boundaries
- Paid/credit-consuming adaptation jobs require **both** `ADAPTION_ENABLED=true`, valid `ADAPTION_API_KEY`, and explicit operator confirmation (`approved=true` on `POST /api/adaption/run` or `approved=True` in `AdaptationRunner.execute_adaptation`).
- `KnowledgeValidator` rejects records containing unsafe shell/prompt-injection patterns, unsupported fault categories, unauthorized actions, or fabricated `verified_recovery=True` claims.
- Approved knowledge is stored in `AdaptionKnowledgeStore` (`datasets/adaption/adapted_knowledge.jsonl` or fallback reviewed `incident_reasoning.csv`) and retrieved strictly as **advisory context** for Gemini RCA — it **never** enters L1/L2 verified recovery memory.
- `export_sanitized_feedback()` (`backend/intelligence/adaption/feedback_exporter.py`) scrubs secrets (`AIza...`, `pt_live_...`, `Bearer ...`) before writing L3 operational feedback batches to `datasets/adaption/feedback_exports/`.
