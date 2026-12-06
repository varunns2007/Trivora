import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import type {
  BenchmarkResponse,
  EventRecord,
  Incident,
  IncidentDetailResponse,
  KpiHistoryPoint,
  MemorySnapshot,
  ModelsResponse,
  ServiceId,
  SettingsResponse,
  StatsResponse,
  Telemetry,
  TelemetryHistoryPoint,
} from "../types/api";

const MAX_TELEMETRY_POINTS = 60;
const MAX_KPI_POINTS = 40;

export interface SentinelDataState {
  connected: boolean;
  lastUpdated: string | null;
  error: string | null;
  services: Telemetry[];
  telemetryHistory: Record<ServiceId, TelemetryHistoryPoint[]>;
  kpiHistory: KpiHistoryPoint[];
  incidents: Incident[];
  selectedIncidentId: string | null;
  selectedDetail: IncidentDetailResponse | null;
  stats: StatsResponse | null;
  events: EventRecord[];
  models: ModelsResponse | null;
  memory: MemorySnapshot | null;
  benchmarks: BenchmarkResponse | null;
  settings: SettingsResponse | null;
}

export function useSentinelData(pollMs = 1000) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [state, setState] = useState<SentinelDataState>({
    connected: false,
    lastUpdated: null,
    error: null,
    services: [],
    telemetryHistory: { gateway: [], orders: [], inventory: [] },
    kpiHistory: [],
    incidents: [],
    selectedIncidentId: null,
    selectedDetail: null,
    stats: null,
    events: [],
    models: null,
    memory: null,
    benchmarks: null,
    settings: null,
  });

  const refresh = useCallback(async () => {
    try {
      const [svcRes, incRes, statsRes, evRes, modRes, memRes, benchRes, setRes] =
        await Promise.all([
          api.getServices(),
          api.getIncidents(),
          api.getStats(),
          api.getEvents(0, 100),
          api.getModels(),
          api.getMemory(),
          api.getBenchmarks(),
          api.getSettings(),
        ]);

      const incidents = incRes.incidents || [];
      const activeOrFirst =
        selectedId && incidents.some((i) => i.id === selectedId)
          ? selectedId
          : incidents.find((i) => i.state !== "RESOLVED" && i.state !== "ESCALATED")?.id ||
            incidents[0]?.id ||
            null;

      let detail: IncidentDetailResponse | null = null;
      if (activeOrFirst) {
        detail = await api.getIncidentDetail(activeOrFirst);
      }

      const services = svcRes.services || [];
      const nowIso = new Date().toISOString();
      const label = nowIso.slice(11, 19);
      const epochMs = Date.now();

      setState((prev) => {
        const nextTelemetryHistory: Record<ServiceId, TelemetryHistoryPoint[]> = {
          gateway: [...prev.telemetryHistory.gateway],
          orders: [...prev.telemetryHistory.orders],
          inventory: [...prev.telemetryHistory.inventory],
        };

        for (const s of services) {
          const recErr =
            s.recent_requests && s.recent_requests > 0 && s.recent_error_rate !== undefined && s.recent_error_rate !== null
              ? s.recent_error_rate
              : s.error_rate ?? 0;
          const recP95 =
            s.recent_requests && s.recent_requests > 0 && s.recent_p95_ms !== undefined && s.recent_p95_ms !== null
              ? s.recent_p95_ms
              : s.p95_ms ?? 0;
          const point: TelemetryHistoryPoint = {
            ts: s.timestamp || nowIso,
            label,
            epochMs,
            health: s.health,
            current_health_status: s.current_health_status || (s.health === "down" ? "down" : "healthy"),
            rps: Number((s.rps ?? 0).toFixed(2)),
            p95_ms: Number((s.p95_ms ?? 0).toFixed(1)),
            recent_p95_ms: Number(recP95.toFixed(1)),
            error_rate_pct: Number(((s.error_rate ?? 0) * 100).toFixed(1)),
            recent_error_rate_pct: Number((recErr * 100).toFixed(1)),
            cpu_pct: Number((s.cpu_pct ?? 0).toFixed(2)),
            memory_mb: Number((s.memory_mb ?? 0).toFixed(1)),
          };
          const arr = nextTelemetryHistory[s.service];
          arr.push(point);
          if (arr.length > MAX_TELEMETRY_POINTS) {
            nextTelemetryHistory[s.service] = arr.slice(-MAX_TELEMETRY_POINTS);
          }
        }

        const l1Tot = (statsRes.l1_hits || 0) + (statsRes.l1_misses || 0);
        const kpiPt: KpiHistoryPoint = {
          label,
          healthy_services: statsRes.healthy_services ?? 0,
          active_incidents: statsRes.active_incidents ?? 0,
          mttr_s:
            statsRes.mttr_ms !== null && statsRes.mttr_ms !== undefined
              ? Number((statsRes.mttr_ms / 1000).toFixed(2))
              : null,
          l1_hit_rate_pct:
            l1Tot > 0 ? Number((((statsRes.l1_hits || 0) / l1Tot) * 100).toFixed(1)) : null,
          llm_calls: statsRes.llm_calls ?? 0,
          verified_rate_pct:
            statsRes.verified_success_rate !== null && statsRes.verified_success_rate !== undefined
              ? Number((statsRes.verified_success_rate * 100).toFixed(1))
              : null,
        };
        const nextKpiHistory = [...prev.kpiHistory, kpiPt].slice(-MAX_KPI_POINTS);

        return {
          connected: true,
          lastUpdated: nowIso,
          error: null,
          services,
          telemetryHistory: nextTelemetryHistory,
          kpiHistory: nextKpiHistory,
          incidents,
          selectedIncidentId: activeOrFirst,
          selectedDetail: detail,
          stats: statsRes,
          events: (evRes.events || []).slice(-100).reverse(),
          models: modRes,
          memory: memRes,
          benchmarks: benchRes,
          settings: setRes,
        };
      });
    } catch (err) {
      setState((prev) => ({
        ...prev,
        connected: false,
        error: err instanceof Error ? err.message : "Failed to reach controller API",
      }));
    }
  }, [selectedId]);

  const hasActiveIncident = state.incidents.some(
    (i) => i.state !== "RESOLVED" && i.state !== "ESCALATED"
  );
  const effectivePollMs = hasActiveIncident ? Math.min(pollMs, 750) : pollMs;

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      void refresh();
    }, effectivePollMs);
    return () => window.clearInterval(timer);
  }, [refresh, effectivePollMs]);

  return {
    ...state,
    effectivePollMs,
    selectIncident: setSelectedId,
    refresh,
  };
}
