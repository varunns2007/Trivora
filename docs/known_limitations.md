# SentinelLoop — Known Limitations & Scope Boundaries

1. **Domain Mismatch (RCAEval vs Custom SentinelLoop Microservices):**
   Isolation Forest and Random Forest were trained on RCAEval Online Boutique microservices (`RE1-OB` and `RE2-OB`). Live compatibility testing against SentinelLoop's custom Python microservice ([app.py](file:///C:/Users/varun/OneDrive/Desktop/Project%20Sentinel/app.py)) confirmed that out-of-distribution live telemetry triggers lower Isolation Forest decision scores and causes Random Forest to abstain cleanly (`confidence=0.30 < 0.85`), safely deferring to deterministic specialists (`LocalSpecialist`, `ReleaseAnalyzer`) and Gemini RCA. Do not claim production generalization across arbitrary clusters without retraining on target infrastructure telemetry.
2. **External Provider Credentials & Quotas:**
   - **Gemini API:** Live testing hit Google's free-tier daily quota (`429 RESOURCE_EXHAUSTED`, 500 req/day on `gemini-3.5-flash-lite`) after earlier successful calls (`481` tokens, `4825.19 ms`). When rate-limited or offline, `ModelRouter` falls back safely to `DeterministicFallbackProvider`.
   - **Adaption AI Labs:** `ADAPTION_API_KEY` is not yet configured (`ADAPTION_ENABLED=false`), so live cloud adaptation upload/execution remains untested against the live Adaption API endpoint (verified with unit-tested mock SDK + local dataset preparation and validation).
3. **Docker vs Local HTTP Mode:**
   Docker Desktop/Engine is not installed on this Windows host, so container stop/start and `orders:v2` → `orders:v1` container image rollback could not be executed against a live Docker daemon (`test_docker_compose_config_valid` skipped). Local `INFRA_MODE=http` simulates transient fault reset only and must not be represented as real container replacement.
4. **Single-Worker Controller:**
   In-process `TTLCache` and per-service `asyncio.Lock` require `uvicorn --workers 1`.
5. **Disabled P0 Features:**
   `scale` action remains disabled in `SafetyPolicy` without real replica load balancing.
