# SentinelLoop — Known Limitations & Scope Boundaries

1. **External LLM Free-Tier Quota Exhaustion (`gemini-3.5-flash-lite`):**
   Live testing hit Google's free-tier daily quota (`429 RESOURCE_EXHAUSTED`, 500 requests/day on `gemini-3.5-flash-lite`). SentinelLoop's persistent circuit breaker suspends Gemini calls until daily quota reset (`2026-12-06T07:59:59Z`) and routes safely via L1/L2 memory, deterministic rules, Random Forest RCA, and `DeterministicFallbackProvider`. Because Gemini quota is currently suspended, live Adaption-enhanced Gemini inference could not be re-verified after quota exhaustion.
2. **Docker vs Host Hardware Scope & Excluded Fault Classes:**
   - Standard bridge containers (`gateway`, `orders`, `inventory`) lack block I/O (`disk_stress`) and `NET_ADMIN` `tc/netem` (`packet_loss`) telemetry, so Docker-domain evaluation covers the 5 measurable classes (`healthy`, `cpu_overload`, `memory_pressure`, `network_delay`, `socket_failure`) across 20 controlled runs (`test` splits: IF F1 = `0.9091`, RF accuracy = `1.0` at `58.33%` abstention coverage).
   - Concurrent recovery race: during rapid sequential outage injection (`inventory` stopped), transient downstream errors on `orders` inside the 30s sliding window can overlap `IndependentVerifier`'s 12s `/work` probe window, causing conservative verification failure + negative-memory recording until cleared.
3. **Render Free Tier Cold Starts & Rate Limits:**
   - The standalone cloud ML service (`https://trivora-c41x.onrender.com`, 512 MB RAM, 0.1 CPU, 1 worker) falls back automatically (`15s` cooldown) to in-process local scikit-learn inference whenever Render cold-starts, times out, or lacks `CLOUD_API_TOKEN`.
4. **Single-Worker Controller & P0 Guardrails:**
   - In-process `TTLCache` and per-service `asyncio.Lock` require `uvicorn --workers 1`.
   - `scale` actions remain disabled in `SafetyPolicy` without replica orchestration.
