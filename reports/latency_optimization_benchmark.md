# SentinelLoop — Ultra-Low-Latency Recovery & Reliability Report

## 1. Before vs. After Recovery Performance

Baseline measurements were captured prior to optimization on the live 5-container Docker Compose stack (`25.64s` for repeated `orders` `socket_failure` with L1 hit; `35.65s` for external `docker stop sentinelloop-inventory`).  
Controlled multi-trial benchmark runs (`reports/latency_benchmark_results.csv`, `reports/latency_benchmark_summary.json`) and final post-fix verification achieved the following measured results:

| Scenario | Metric | Baseline | Optimized (5-Trial Benchmark) | Post-Fix Live Check |
|---|---|---|---|---|
| **A. Repeated `orders` `socket_failure` (L1/L2 Hit)** | Initial Verified Resolution (Wall-Clock) | `25.64s` | **Min:** `9.68s` · **Med:** `10.57s` · **p95:** `11.05s` | `7.18s` (L1 hit) |
| **A. Repeated `orders` `socket_failure`** | Controller Internal Recovery (`total_recovery_ms`) | — | **Min:** `6.61s` · **Med:** `6.88s` · **p95:** `7.04s` | `6.42s` |
| **A. Repeated `orders` `socket_failure`** | Success / LLM Calls / Sustained | `1/1`, `0` LLM | **5/5 Resolved**, **0 LLM calls**, **5/5 Sustained** | **1/1 Resolved**, `0` LLM |
| **B. External `docker stop` (`inventory`)** | Initial Verified Resolution (Wall-Clock) | `35.65s` | **Min:** `8.98s` · **Med:** `9.34s` · **p95:** `10.03s` | `9.37s` (`docker_event`) |
| **B. External `docker stop` (`inventory`)** | Controller Internal Recovery (`total_recovery_ms`) | — | **Min:** `8.57s` · **Med:** `8.73s` · **p95:** `9.56s` | `8.85s` |
| **B. External `docker stop` (`inventory`)** | Trigger / LLM Calls / Sustained | Polling, `0` LLM | **5/5 `docker_event`**, **0 LLM calls**, **5/5 Sustained** | `docker_event`, `0` LLM |
| **C. Unfamiliar Faults (`ML / Gemini`)** | Initial Verified Resolution (Wall-Clock) | ~`30s+` | **4/5 Resolved**, **Med:** `16.21s` (1 escalated on `734ms` probe spike), **5 LLM calls** (`8,193` tokens) | `12.29s` (`RESOLVED`) |
| **D. Delayed Post-Recovery Relapse** | Relapse Detection & L1 Invalidation | N/A | **1/1 Relapse caught**, `0` remaining L1 entries for fingerprint | **Relapse caught**, `l1=0` |

### Stage-by-Stage Latency Breakdown (Scenario A Median vs Scenario B Median)
- **Telemetry `collect()` (3 services):** Reduced from `5,351 ms` sequential (`2,018 ms` parallel) to `<10 ms` by moving `docker container.stats(stream=False)` (`~2,000 ms`) to a non-blocking background cache and reusing pooled `httpx.AsyncClient` connections.
- **Fault Detection:** `docker_event` detects stopped containers in `0.62–1.51s` (excluding `kill` pre-death signal); polling runs at `0.75s` with recent `6s` window evaluation.
- **Intelligence Routing & Policy:** L1/L2 cache lookup `<0.2 ms`; deterministic `service_down` `<0.2 ms` (bypassing unnecessary Render/Gemini calls); Gemini timeout increased to `12.0s`.
- **Execution + Readiness:** Container start/restart timeout reduced to `3s`; readiness check polls `/health` + container state at `80 ms` (`0.78–0.87s` for `orders`, `3.17–3.27s` for `inventory` cold Python start).
- **Adaptive Verification (`FAST` profile):** Six fresh `/work` probes over `~4.5–5.1s` plus parallel non-blocking health checks (`5.35–5.81s` total verification for `orders`; `7.74–7.88s` including readiness for `inventory`), with automatic extension to `STANDARD` on borderline latency and `35s` background post-recovery monitoring.

---

## 2. Root Causes Identified & Resolved

1. **2-Second `docker stats` Blocking (`infra/adapter.py`):** Synchronous `container.stats(stream=False)` took `~2.0s` per container on every `collect()`, causing `5.35s` sequential stalls during verification and `2.02s` stalls per poll cycle. Fixed via background-refreshed stats caching, `include_stats=False` during verification/readiness, and connection-pooled `httpx.AsyncClient`.
2. **Stale Gateway 30s Rolling Telemetry & False Escalation (`app.py`, `backend/telemetry.py`, `backend/detector.py`, `backend/main.py`):** After `orders` restarted cleanly, `gateway`'s un-restarted 30s sample deque still carried historical `downstream_orders_5xx` / `downstream_orders_unreachable` errors (`27.9%`), causing `gateway` to appear degraded and trigger false `gateway` incidents. Fixed by separating a `6s` recent telemetry window (`recent_error_rate`, `recent_p95_ms`, `recent_requests`) and `10s` log signature TTL while keeping `30s` historical metrics intact, adding downstream-recovery grace, and immediately running 3 fresh `/work` Gateway reassessment probes after downstream recovery.
3. **Docker Event `kill` Deduplication Shadowing (`backend/main.py`):** Listening to `kill` alongside `die`/`stop` triggered a `1.5s` dedup timer while the stopping container still briefly responded to `/health`, dropping the real `die` event. Fixed by filtering to `stop`/`die`/`oom` and recording dedup only after confirming unready health.
4. **L2 Candidate Shadowing (`backend/memory.py`):** `SimilaritySpecialist` selected a single highest-cosine L3 candidate before context validation. Pre-filtering context-compatible candidates prevents incompatible high-cosine entries from shadowing valid L2 matches.
5. **Operator Token & Gemini UX (`frontend/src/services/api.ts`, `frontend/src/pages/CommandCenter.tsx`, `frontend/src/pages/AIIntelligence.tsx`, `backend/intelligence/providers/gemini.py`):**
   - Token storage moved from per-tab `sessionStorage` to origin-scoped `localStorage` with backend verification (`GET /api/auth/verify`), explicit Authorized/Unauthorized badge, Save/Clear controls, and HTTP 401/403 feedback.
   - **Security Note:** Storing `APPROVAL_TOKEN` in `localStorage` persists local demo convenience across reloads/tabs within the exact origin (`localhost:8080` vs `127.0.0.1:8080`), is visible to same-origin scripts, and should only be used for local demo environments alongside backend `_require_auth` verification and Clear Token support.
   - Raised Gemini default timeout from `6.0s` to `12.0s`, cleared stale restart-persisted timeout errors when circuit breaker is `available`, and fixed `Blocked Until` displaying `"Active"` instead of `"None"` when unblocked.

---

## 3. Automated Test & Build Results
- **Automated `pytest` Suite:** `47 passed, 1 skipped` (`tests/end_to_end/test_live_services.py::test_docker_compose_config_valid` skipped inside the controller container where `docker` CLI is absent). Includes `tests/unit/test_latency_optimization.py` covering verification profiles, L2 compatibility filtering, Docker event fast-tracking, readiness early exit & adaptive extension, post-recovery relapse invalidation, latency breakdown API, Gateway residual error filtering, and `/api/auth/verify` + `/api/demo/readiness`.
- **Frontend Production Build (`npm --prefix frontend run build`):** `tsc -b && vite build` passed cleanly (`0` TypeScript/build errors).
- **Live Docker Stack (`docker compose ps`):** All 5 containers rebuilt and verified healthy (`gateway`, `orders`, `inventory`, `controller`, `dashboard`).
