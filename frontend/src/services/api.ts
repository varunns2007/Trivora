import type {
  BenchmarkResponse,
  EventRecord,
  Incident,
  IncidentDetailResponse,
  MemorySnapshot,
  ModelsResponse,
  ServiceId,
  SettingsResponse,
  StatsResponse,
  Telemetry,
} from "../types/api";

const TOKEN_STORAGE_KEY = "sentinelloop_approval_token";

export function getStoredToken(): string {
  return sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
}

export function setStoredToken(token: string): void {
  if (token.trim()) {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, token.trim());
  } else {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const errBody = await resp.json();
      if (errBody?.detail) detail = String(errBody.detail);
    } catch {
      // ignore parse failure
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

function authHeaders(): Record<string, string> {
  const token = getStoredToken();
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) {
    headers["X-Approval-Token"] = token;
  }
  return headers;
}

export const api = {
  getHealth: () => fetchJson<{ status: string }>("/api/health"),
  getServices: () => fetchJson<{ services: Telemetry[] }>("/api/services"),
  getIncidents: () => fetchJson<{ incidents: Incident[] }>("/api/incidents"),
  getIncidentDetail: (id: string) =>
    fetchJson<IncidentDetailResponse>(`/api/incidents/${encodeURIComponent(id)}`),
  getStats: () => fetchJson<StatsResponse>("/api/stats"),
  getEvents: (after = 0, limit = 100) =>
    fetchJson<{ events: EventRecord[] }>(`/api/events?after=${after}&limit=${limit}`),
  getModels: () => fetchJson<ModelsResponse>("/api/models"),
  getMemory: () => fetchJson<MemorySnapshot>("/api/memory"),
  getBenchmarks: () => fetchJson<BenchmarkResponse>("/api/benchmarks"),
  getSettings: () => fetchJson<SettingsResponse>("/api/settings"),

  submitApproval: (incidentId: string, attemptId: string, decision: "approve" | "deny") =>
    fetchJson<{ incident_id: string; attempt_id: string; decision: string; state: string }>(
      `/api/incidents/${encodeURIComponent(incidentId)}/approval`,
      {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({ attempt_id: attemptId, decision }),
      }
    ),

  injectFault: (service: ServiceId, mode: string) =>
    fetchJson<{ ok: boolean; service: ServiceId; mode: string; detail: string }>(
      "/api/demo/faults",
      {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({ service, mode }),
      }
    ),

  runBenchmarks: (repetitions = 2) =>
    fetchJson<BenchmarkResponse>(`/api/benchmarks/run?repetitions=${repetitions}`, {
      method: "POST",
      headers: authHeaders(),
    }),

  updateSettings: (payload: { promotion_policy?: string; benchmark_mode?: string }) =>
    fetchJson<SettingsResponse>("/api/settings", {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify(payload),
    }),

  getAdaptionStatus: () => fetchJson<Record<string, unknown>>("/api/adaption/status"),
  prepareAdaptionDatasets: (maxRows = 100) =>
    fetchJson<Record<string, unknown>>(`/api/adaption/prepare?max_rows=${maxRows}`, {
      method: "POST",
      headers: authHeaders(),
    }),
  runAdaptionJob: (maxRows = 100) =>
    fetchJson<Record<string, unknown>>(`/api/adaption/run?approved=true&max_rows=${maxRows}`, {
      method: "POST",
      headers: authHeaders(),
    }),
  exportAdaptionFeedback: () =>
    fetchJson<Record<string, unknown>>("/api/adaption/feedback/export", {
      method: "POST",
      headers: authHeaders(),
    }),
};
