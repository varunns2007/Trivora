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

SentinelLoop uses **exactly two** trained ML models alongside deterministic algorithms and external providers:

| ID | Model | Kind | Role |
|---|---|---|---|
| Model B | `isolation_forest` | **Trained ML** (`scikit-learn`) | Multivariate anomaly detector trained on healthy RCAEval 30s windows |
| Model H | `random_forest_rca` | **Trained ML** (`scikit-learn`) | 6-class operational failure classifier with calibrated abstention (`0.85`) |
| Model A | `statistical_mad` | Deterministic | 30-sample median/MAD latency & error rules + 2-probe outage rule |
| Model D | `dependency_graph_rca` | Deterministic (`networkx`) | Traverses `Gateway -> Orders -> Inventory` to isolate root cause |
| Model E | `l2_cosine_similarity` | Similarity (`numpy`) | Masked vector comparison over compatible L3 knowledge |
| Model F | `release_correlation` | Deterministic | Correlates `orders:v2` + `checkout_handler_error` -> rollback to `v1` |
| Model G | `gemini_flash` | External LLM (`google-genai`) | Structured Pydantic JSON RCA using Adaption advisory knowledge |

## 5. Adaption AI Labs Integration

`backend/intelligence/adaption/` and `backend/intelligence/providers/adaption_interface.py` integrate Adaption Adaptive Data (`adaption==0.20.0`) behind `ADAPTION_ENABLED=false` and `ADAPTION_API_KEY`:
1. Generates training-only diagnostic datasets (`datasets/adaption/`), never touching held-out test runs.
2. Enforces explicit operator approval (`approved=true`) before launching paid adaptation jobs.
3. Validates all imported records via `KnowledgeValidator` and stores them strictly as advisory context for Gemini RCA (never entering L1/L2 operational memory).
4. Exports sanitized L3 incident feedback batches (`datasets/adaption/feedback_exports/`) with secrets redacted.
