# SentinelLoop — System Architecture & Memory Design

## 1. System Architecture Diagram

```text
+-------------------------------------------------------------------+
|                   OWNED TARGET INFRASTRUCTURE                     |
|   [Gateway :8000]  --->  [Orders :8000]  --->  [Inventory :8000]  |
+---------+-----------------------+-----------------------+---------+
          | /health, /metrics     |                       |
          v                       v                       v
+-------------------------------------------------------------------+
|  InfraAdapter (infra/adapter.py) — ONLY component with Docker SDK |
+---------+-----------------------------------------------+---------+
          | raw metrics                                   ^ idempotent actions
          v                                               |
+---------------------------+                   +---------+---------+
| TelemetryNormalizer       |                   | RecoveryExecutor  |
| IncidentDetector (A,B,C,D)|                   | SafetyPolicy      |
+---------+-----------------+                   +---------+---------+
          | Incident (SHA-256 fingerprint)                ^
          v                                               |
+---------------------------------------------------------+---------+
|                   RecoveryWorkflow (backend/workflow.py)          |
|  1. HierarchicalMemory Lookup: L1 TTLCache -> L2 Cosine -> L3 DB  |
|  2. Context Validation & Negative Memory Suppression              |
|  3. ModelRouter -> Specialists (A-F) | Gemini (G) | Fallback      |
|  4. EvidenceValidator -> SafetyPolicy -> Approval Gate (120s TTL) |
|  5. IndependentVerifier (10s grace, 6x /work, p95 <= 400ms)       |
|  6. Verify-or-Pivot -> L3 SQLite Persistence -> L1 Promotion      |
+---------------------------------------------------------+---------+
          | REST (/api/*, 2s polling)
          v
+-------------------------------------------------------------------+
|     Enterprise Operations Console (React + TypeScript + Vite)     |
+-------------------------------------------------------------------+
```

## 2. Operational Workflow & State Machine

```text
DETECTED -> INVESTIGATING -> AWAITING_APPROVAL (rollback / high risk)
                          -> EXECUTING (auto-authorized low risk)
AWAITING_APPROVAL -> EXECUTING (approved) | ESCALATED (denied / expired)
EXECUTING -> VERIFYING | RECOVERY_FAILED
VERIFYING -> RESOLVED (6/6 live probes, p95 <= 400ms, health & version ok)
          -> RECOVERY_FAILED
RECOVERY_FAILED -> INVESTIGATING (Verify-or-Pivot, max 2 attempts)
                -> ESCALATED (exhausted or unsafe)
```

Only `backend/workflow.py` (`RecoveryWorkflow`) transitions `IncidentState`. Every transition and attempt record is persisted to SQLite before returning.

## 3. Hierarchical Operational Memory

| Tier | Implementation | Purpose | Governance |
|---|---|---|---|
| **L1** | `cachetools.TTLCache(maxsize=256, ttl=900)` | Sub-millisecond exact SHA-256 fingerprint reuse | Must pass context validation + negative memory check; rebuilds from L3 on restart |
| **L2** | NumPy masked cosine similarity (`threshold >= 0.90`) | Advisory retrieval across compatible service/version/config | Cannot independently authorize recovery; requires matching causal signatures |
| **L3** | SQLite WAL (`incidents`, `attempts`, `knowledge`, `events`, `benchmarks`) | Durable positive & negative operational memory | Primary key `(fingerprint, action_key)`; trust score `T=(S+1)/(S+F+2)` |

### Promotion & Negative Memory
- **MVP policy (`PROMOTION_POLICY=mvp`)**: 1 verified success (`failures == 0`) qualifies eligible low-risk actions for L1 reuse.
- **Enhanced policy (`PROMOTION_POLICY=enhanced`)**: Requires `>= 3` successes and `Trust >= 0.80`.
- **Negative memory**: Failed actions decrement trust, invalidate matching L1 entries, and suppress that action only within equivalent fingerprint contexts (never globally blacklisting `restart`).

## 4. Intelligence Models & Routing

| ID | Model | Kind | Role |
|---|---|---|---|
| Model A | `statistical_mad` | Deterministic | 30-sample median/MAD latency & error rules + 2-probe outage rule |
| Model B | `isolation_forest` | Trained ML (`scikit-learn`) | Multivariate anomaly detector trained strictly on healthy samples |
| Model C | `linear_trend_predictor` | Trained ML (`scikit-learn`) | Linear regression forecasting memory threshold crossings (advisory) |
| Model D | `dependency_graph_rca` | Deterministic (`networkx`) | Traverses `Gateway -> Orders -> Inventory` to isolate root cause |
| Model E | `l2_cosine_similarity` | Similarity (`numpy`) | Masked vector comparison over compatible L3 knowledge |
| Model F | `release_correlation` | Deterministic | Correlates `orders:v2` + `checkout_handler_error` -> rollback to `v1` |
| Model G | `gemini_flash` | External LLM (`google-genai`) | Structured Pydantic JSON RCA for unfamiliar/ambiguous failures (6s deadline) |

## 5. Future Adaption AI Integration Guide

`backend/intelligence/providers/adaption_interface.py` defines `AdaptionProvider` implementing `IntelligenceProvider` (`is_available`, `capabilities`, `diagnose`, `recommend`) behind `ADAPTION_ENABLED=false`.

When verified Adaption AI SDK endpoints and credentials are available:
1. Implement `diagnose` and `recommend` inside `AdaptionProvider` using `ADAPTION_ENABLED=true`.
2. Register `AdaptionProvider` in `ModelRouter` without altering `backend/schemas.py`, `backend/memory.py`, `backend/policy.py`, `backend/workflow.py`, or `backend/verifier.py`.
3. All candidate plans produced by Adaption AI continue to pass `EvidenceValidator`, `SafetyPolicy`, and `IndependentVerifier`.
