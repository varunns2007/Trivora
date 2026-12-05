# SentinelLoop — Deployment, Demo & Operations Guide

## 1. AWS EC2 Deployment Guide

### Prerequisites
- Ubuntu 22.04/24.04 EC2 instance (`t3.medium` or `t3.small`, minimum **2 vCPU / 4 GB RAM**).
- Docker Engine + Docker Compose plugin + Git installed.
- Security Group: allow SSH (`22`) **restricted to your team IP only**. Do **not** expose ports `8000` or internal controller/database ports publicly.

### Deployment Steps
```bash
git clone <repository-url> sentinelloop
cd sentinelloop
cp .env.example .env
# Edit .env and set GEMINI_API_KEY, APPROVAL_TOKEN, DEMO_MODE=true
./scripts/deploy_ec2.sh
```

### Secure Access via SSH Tunnel
```bash
ssh -L 8080:127.0.0.1:8080 ubuntu@<ec2-public-ip>
```
Open `http://localhost:8080` in your local browser.

### Backup & Restore SQLite Persistence
```bash
docker compose exec controller sqlite3 /data/sentinel.db ".backup '/data/sentinel_backup.db'"
docker cp sentinelloop-controller:/data/sentinel_backup.db ./sentinel_backup.db
```

---

## 2. Four-Minute Live Demo Script

1. **0:00 — Healthy Cloud Baseline**
   - Open **Command Center** and **Infrastructure**.
   - Show `Gateway → Orders → Inventory` healthy at `2 req/s`, `v1`, low latency, `0%` errors.
2. **0:30 — Unfamiliar Incident (Gemini RCA + Verification)**
   - Trigger `Scenario 2/3: Inject Ambiguous Orders Fault`.
   - Show Model A detection, **L1/L2 miss**, **ModelRouter** selecting **Gemini Flash**, `EvidenceValidator` checking cited evidence IDs, autonomous restart, and **Independent Verification** (`6/6` probes, `p95 <= 400ms`), followed by L1 promotion in **Operational Memory**.
3. **1:30 — Repeated Compatible Incident (L1 Cache Hit)**
   - Re-inject the identical fault.
   - Show **L1 Exact Cache Hit**, context validation success, **LLM call bypassed** (`llm_calls` unchanged), and rapid recovery.
4. **2:15 — Faulty Deployment & Human-Gated Rollback (or Verify-or-Pivot)**
   - Trigger `Scenario 5: Deploy Faulty Orders v2`.
   - Show Release Correlation (`Model F`) identifying `orders:v2` regression and pausing in `AWAITING_APPROVAL`.
   - Authorize rollback in **Recovery Center** using `APPROVAL_TOKEN`; verify `orders` restores to `v1` and passes 6/6 live probes.
5. **3:15 — Measured Benchmark Comparison & Limitations**
   - Open **Performance Analytics** and review measured `llm_first` vs `memory_adaptive` results (LLM calls avoided, diagnosis latency, success rate, transparent pricing assumptions).

---

## 3. Known Limitations & Disclosures

- **Single-worker controller**: In-process `TTLCache` and workflow locks require `--workers 1`. Horizontal controller scaling would require shared distributed locking and shared cache.
- **Docker host dependency**: Full container stop/start/rollback (`INFRA_MODE=docker`) requires Docker Engine/Desktop with `/var/run/docker.sock` mounted exclusively to the controller container. When Docker is unavailable, `INFRA_MODE=http` and the isolated test/benchmark harness cover logic and ASGI microservice flows, while container image replacement remains unverified until run on Docker.
- **Live Gemini API**: Requires a valid `GEMINI_API_KEY` environment secret. When absent or timed out (>6s), the deterministic fallback safely takes over or escalates.
- **Pre-existing/Third-Party Dependencies**: Built using FastAPI, Pydantic, Uvicorn, httpx, cachetools, NumPy, scikit-learn, NetworkX, Docker SDK for Python, Google GenAI SDK, React, TypeScript, Vite, Tailwind CSS, Recharts, and Lucide React.
