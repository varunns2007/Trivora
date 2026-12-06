# SentinelLoop — Known Limitations & Scope Boundaries

1. **External LLM Free-Tier Rate & Daily Quota Bounds (`gemini-3.5-flash-lite`):**
   - Live Gemini authentication, quota availability, and Adaption-augmented incident RCA were verified end-to-end on the updated API key (`gemini-3.5-flash-lite`, incident `97174e2b`, `1675` tokens, `2568.08 ms` routing duration, `57` Adaption cloud records active).
   - Google AI Studio free-tier quotas (500 requests/day per project/key and per-minute RPM caps) remain finite; if exhausted later, SentinelLoop's persistent SQLite circuit breaker suspends calls safely and falls back to L1/L2 memory, deterministic specialists, Random Forest RCA, and `DeterministicFallbackProvider`.
2. **Docker Scope & Upstream Cascade Handling:**
   - Standard bridge containers (`gateway`, `orders`, `inventory`) lack block I/O (`disk_stress`) and `NET_ADMIN` `tc/netem` (`packet_loss`) telemetry, so Docker-domain evaluation covers the 5 measurable classes (`healthy`, `cpu_overload`, `memory_pressure`, `network_delay`, `socket_failure`) across 20 controlled runs (`IF Docker test F1=0.9091`, `RF Docker test accuracy=1.0` at `58.33%` abstention coverage).
   - Earlier concurrent verification races (`303a3969`) triggered transient downstream probe failures; `IncidentDetector` now defers upstream caller incidents (`orders`, `gateway`) while a transitive dependency recovery is active, restoring deterministic `service_down` container recovery (`51d1f00f`, `6/6` probes, `p95=48.26 ms`).
3. **Render Free Tier Constraints (`https://trivora-c41x.onrender.com`):**
   - Hosted on 0.1 CPU / 512 MB RAM with 1 worker; subject to external network latency (`~300-680 ms`) and free-tier spin-down cold starts. Controller enforces `CLOUD_TIMEOUT_SECONDS=5.0` and a `15s` cooldown, falling back automatically to in-process local scikit-learn models.
4. **Single-Worker Controller & P0 Guardrails:**
   - In-process `TTLCache` and per-service `asyncio.Lock` require `uvicorn --workers 1`.
   - `scale` actions remain disabled in `SafetyPolicy` without replica orchestration.
