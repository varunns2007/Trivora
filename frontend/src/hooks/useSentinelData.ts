import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import type {
  BenchmarkResponse,
  EventRecord,
  Incident,
  IncidentDetailResponse,
  MemorySnapshot,
  ModelsResponse,
  SettingsResponse,
  StatsResponse,
  Telemetry,
} from "../types/api";

export interface SentinelDataState {
  connected: boolean;
  lastUpdated: string | null;
  error: string | null;
  services: Telemetry[];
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

      setState({
        connected: true,
        lastUpdated: new Date().toISOString(),
        error: null,
        services: svcRes.services || [],
        incidents,
        selectedIncidentId: activeOrFirst,
        selectedDetail: detail,
        stats: statsRes,
        events: (evRes.events || []).slice(-100).reverse(),
        models: modRes,
        memory: memRes,
        benchmarks: benchRes,
        settings: setRes,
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
    selectIncident: setSelectedId,
    refresh,
  };
}
