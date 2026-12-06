# SentinelLoop — Memory-Adaptive Autonomous Cloud Operations

**Core Innovation:** Recovery-Verified Hierarchical Operational Memory with Adaptive Intelligence Allocation.  
**Operational Cycle:** `Monitor → Detect → Remember → Diagnose → Authorize → Recover → Verify → Learn`

SentinelLoop monitors an interconnected three-tier microservice stack (`Gateway → Orders → Inventory`), correlates cascading failures along service dependencies, checks hierarchical operational memory (**L1 TTLCache → L2 Cosine Similarity → L3 SQLite**) before invoking generative AI (**Gemini Flash**), governs every action with an independent deterministic **SafetyPolicy** and human approval gate, verifies actual post-action recovery via live probes, and learns from both successes and failures (**Verify-or-Pivot** + negative memory).

---

## Repository Structure

```text
app.py                      # Starter-compatible microservice (Gateway / Orders / Inventory)
Dockerfile                  # Microservice image (supports SERVICE_VERSION=v1|v2)
Dockerfile.controller       # Single-worker SentinelLoop controller image
Dockerfile.frontend         # React/Vite + Nginx reverse proxy image
compose.yaml                # Full stack orchestration (bound to 127.0.0.1:8000 & :8080)
nginx.conf                  # Same-origin /api/ proxy to controller
requirements.txt            # Pinned Python 3.11 dependencies
.env.example                # Environment variable template

contracts/fixtures/         # Frozen Contract A/B/C valid & invalid JSON fixtures
backend/
  main.py                   # FastAPI controller & Contract C + additive HTTP APIs
  schemas.py                # Frozen Pydantic schemas (Telemetry, Incident, Plan, API)
  telemetry.py              # Telemetry normalization & 30s rolling baselines
  detector.py               # Anomaly detection & dependency-aware correlation
  fingerprint.py            # Canonical sorted SHA-256 fingerprinting & L2 vectors
  router.py                 # Adaptive ModelRouter with routing metadata logging
  ai.py                     # EvidenceValidator & Gemini/Fallback diagnostician
  memory.py                 # L1 TTLCache, L2 similarity, context validation, negative memory
  db.py                     # L3 SQLite persistence (WAL mode, parameterized SQL)
  policy.py                 # Deterministic safety policy (allowlists, locks, cooldowns, TTL)
  executor.py               # Per-service locked recovery execution
  verifier.py               # Independent verification (10s grace, 6x /work, p95<=400ms)
  workflow.py               # Central state machine & Verify-or-Pivot engine
  intelligence/
    interfaces.py           # BaseSpecialist & IntelligenceProvider abstractions
    registry.py             # Central ModelRegistry with per-model instrumentation
    specialists/            # Isolation Forest, Random Forest RCA, statistical, dependency, similarity, release
    providers/              # Gemini (Model G), LocalSpecialist, Fallback, AdaptionProvider
    adaption/               # Adaption SDK client, dataset builder, runner, validator, store, feedback exporter
training/                   # RCAEval extraction, preprocessing, 25-feature extraction, splitting & evaluation
infra/
  adapter.py                # Restricted Docker/HTTP infrastructure adapter (idempotent by attempt_id)
  load_generator.py         # Continuous 2 req/s Gateway /work traffic generator
  fault_injector.py         # Authenticated fault injection restricted to owned demo services
frontend/                   # React + TypeScript + Vite + Tailwind + Recharts enterprise console
tests/                      # Unit, integration, and end-to-end test suites
benchmarks/                 # Controlled LLM-first vs Memory-adaptive benchmark runner
docs/                       # Architecture, deployment, demo script, and limitations
scripts/                    # Local dev & EC2 deployment helpers
```

---

## Quick Start (Docker Compose)

1. Copy `.env.example` to `.env` and set `GEMINI_API_KEY` and a strong `APPROVAL_TOKEN`:
   ```bash
   cp .env.example .env
   ```
2. Build the tagged `orders:v2` image (for Scenario 5 rollback) and start the stack:
   ```bash
   docker compose --profile build-v2 build orders_v2_image
   docker compose up -d --build
   docker compose ps
   ```
3. Open the Enterprise Operations Console at `http://localhost:8080` and Gateway at `http://localhost:8000/work`.

---

## Local Development (Without Docker)

```powershell
# 1. Install Python dependencies
python -m pip install -r requirements.txt

# 2. Install & build frontend
cd frontend
npm install
npm run build
cd ..

# 3. Train & evaluate Isolation Forest + Random Forest on RCAEval datasets
python scripts/train_models.py --re1 datasets/raw/RE1-OB.zip --re2 datasets/raw/RE2-OB.zip

# 4. Run unit, integration, and ASGI end-to-end tests
python -m pytest -q

# 5. Run controlled benchmark comparison (LLM-first vs Memory-adaptive)
python -m benchmarks.runner
```

---

## Standalone Cloud ML Inference Service (Render Free Tier)

SentinelLoop deploys a memory-efficient standalone FastAPI ML inference service (`backend/cloud_ml_app.py`) serving the two promoted scikit-learn models (`data/models/isolation_forest.pkl` and `data/models/random_forest_rca.pkl`) with `CLOUD_API_TOKEN` authentication and `--workers 1` for Render Free Web Services (512 MB RAM, 0.1 CPU; measured ~198 MB RSS locally, live at `https://trivora-c41x.onrender.com`). The Docker controller (`backend/intelligence/cloud_client.py`) connects to it using `CLOUD_API_URL` and `CLOUD_API_TOKEN` and automatically falls back to local in-process inference during cloud unavailability or cold starts.

- **Branch:** `deploy/render-cloud-ml` (or `main` on `varunns2007/Trivora`)
- **Requirements:** `requirements-cloud.txt`
- **Build Command:** `pip install -r requirements-cloud.txt`
- **Start Command:** `uvicorn backend.cloud_ml_app:app --host 0.0.0.0 --port $PORT --workers 1`
- **Health Check Path:** `/health`
- **Controller Env Vars:** `CLOUD_API_URL`, `CLOUD_API_TOKEN`, `CLOUD_TIMEOUT_SECONDS=5.0`
- **Protected Endpoints (`Authorization: Bearer <CLOUD_API_TOKEN>` or `x-cloud-token`):** `GET /models`, `POST /v1/infer/anomaly`, `POST /v1/infer/classify`, `POST /v1/infer/diagnose`

---

## Verified Final Submission Metrics (Live + Offline)

- **Render Cloud ML (`https://trivora-c41x.onrender.com`):** `/health` `200 OK` (`isolation_forest: true`, `random_forest_rca: true`, 25 features); verified authenticated inference requests from the Docker controller (`cloud_render`, `859/859` continuous telemetry requests succeeded with `0` fallbacks, avg `362.31 ms`).
- **Live Gemini + Adaption Knowledge Diagnosis:** After updating `GEMINI_API_KEY` and safely resetting the persisted circuit breaker, unseen incident `97174e2b` triggered live `adaption_cloud` advisory retrieval (`57` validated records, `retrieval_count` `0 → 2`), invoked `gemini-3.5-flash-lite` (`tokens_used=1675`, Stage-E latency `2568.08 ms`, model call latency `1385.4 ms`), validated evidence (`e1`, `e2`, `e4`), passed `SafetyPolicy` (`restart:orders:`), and verified `6/6` `/work` probes (`p95=50.76 ms`, `RESOLVED`).
- **External Container Outage Recovery (Live Docker):** After external `docker stop sentinelloop-inventory` (with prior `trust_score=0.5` preserved), incident `51d1f00f` routed deterministically via `local_specialist_provider` (`0.24 ms`, `0` LLM calls), restarted `sentinelloop-inventory`, passed `6/6` `/work` probes (`p95=48.26 ms`, `RESOLVED` in `35.65s`), and updated L3 operational memory (`S=2, F=1, trust_score=0.6`).
- **Hierarchical Memory & Rollback Governance (Live Docker):**
  - Cold recovery (`bbb9d56b`, `RESOLVED` in `27.77s`) promoted to L1/L3; repeated identical fault (`653de1c9`) resolved via **L1 cache** (`llm_call_avoided=true`, `RESOLVED` in `25.64s`).
  - Faulty `orders:v2` rollout (`7c116902`) paused at `AWAITING_APPROVAL` and rolled back to `v1` upon approval (`p95=51.5 ms`, `RESOLVED`).
- **ML Evaluations (`reports/live_ml_evaluation.json`):** Isolation Forest (`RCAEval test F1=0.9482`, `Docker test F1=0.9091`); Random Forest (`RCAEval test macro_F1=0.9829` @ `0.8053` coverage, `Docker test accuracy=1.0` @ `0.5833` coverage).
- **Automated Test Suite:** `40 passed` via `pytest -v`.

---

## Frozen & Additive HTTP Endpoints

| Method & Path | Purpose | Auth |
|---|---|---|
| `GET /api/health` | Controller health check | Public |
| `GET /api/services` | Latest Contract A `Telemetry` for all services | Public |
| `GET /api/incidents` | List correlated incidents | Public |
| `GET /api/incidents/{id}` | Incident detail, plan, attempts, timeline, routing | Public |
| `POST /api/incidents/{id}/approval` | Approve or deny pending action (`403`/`404`/`409`/`422`) | Token (`X-Approval-Token` or `Bearer`) |
| `GET /api/stats` | L1/L2 hits, LLM calls, MTTR, recovery rate | Public |
| `GET /api/events?after=0` | Sequential audit events | Public |
| `GET /api/models` | Registered Models A–G, readiness & routing decisions | Public |
| `GET /api/memory` | L1 cache, L3 entries, trust scores & context validations | Public |
| `GET /api/benchmarks` | Recorded benchmark rows & mode summaries | Public |
| `POST /api/benchmarks/run` | Execute controlled LLM-first vs Memory-adaptive benchmark | Token |
| `POST /api/demo/faults` | Trigger controlled faults on owned demo services | Token |
| `GET/POST /api/settings` | View/update `promotion_policy` (`mvp`/`enhanced`) & mode | `POST` requires Token |

---

## Four-Developer Ownership Map

- **Developer 1 (Infrastructure):** `app.py`, `Dockerfile`, `compose.yaml`, `infra/adapter.py`, `infra/load_generator.py`, `infra/fault_injector.py`
- **Developer 2 (AI & Monitoring):** `backend/telemetry.py`, `backend/detector.py`, `backend/fingerprint.py`, `backend/ai.py`, `backend/router.py`, `backend/intelligence/`
- **Developer 3 (Memory & Recovery):** `backend/db.py`, `backend/memory.py`, `backend/policy.py`, `backend/executor.py`, `backend/verifier.py`, `backend/workflow.py`
- **Developer 4 (Integration & UI):** `backend/schemas.py`, `backend/main.py`, `contracts/fixtures/`, `frontend/`, `benchmarks/`, `docs/`

---

## Additional Documentation

- [Architecture, Memory & Routing Design](docs/architecture.md)
- [Model Training & Evaluation Guide](docs/model_training.md)
- [Shared Feature Schema](docs/model_feature_schema.md)
- [Adaption AI Labs Integration](docs/adaption_integration.md)
- [Evaluation Methodology (Benchmarks A, B & C)](docs/evaluation_methodology.md)
- [AWS EC2 Deployment, Demo Script & Limitations](docs/deployment_and_demo.md)
- [Known Limitations & Scope Boundaries](docs/known_limitations.md)
- [Initial Engineering Audit](reports/initial_engineering_audit.md)
- [Final Engineering Audit](reports/final_engineering_audit.md)
