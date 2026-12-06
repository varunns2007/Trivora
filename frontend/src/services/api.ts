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
  const fromLocal = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (fromLocal) return fromLocal;
  const legacy = sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
  if (legacy) {
    localStorage.setItem(TOKEN_STORAGE_KEY, legacy);
  }
  return legacy;
}

export function setStoredToken(token: string): void {
  const clean = token.trim();
  if (clean) {
    localStorage.setItem(TOKEN_STORAGE_KEY, clean);
    sessionStorage.setItem(TOKEN_STORAGE_KEY, clean);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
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

export interface DemoReadinessResponse {
  overall_ready: boolean;
  containers: Record<string, boolean>;
  all_containers_running: boolean;
  fresh_probe_ok: boolean;
  fresh_probe_latency_ms: number;
  fresh_probe_error: string | null;
  active_incidents: number;
  cooldowns: Record<string, number>;
  max_cooldown_remaining_s: number;
  operator_authorized: boolean;
  l1_socket_failure_ready: boolean;
  l1_cached_action: { type?: string; service?: string; target_version?: string | null } | null;
  l1_cached_root_cause: string | null;
  cloud_ml_connected: boolean;
  gemini_available: boolean;
  gemini_status: string | null;
  blockers: string[];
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

  verifyAuth: () =>
    fetchJson<{ authorized: boolean }>("/api/auth/verify", {
      headers: authHeaders(),
    }),

  getDemoReadiness: () =>
    fetchJson<DemoReadinessResponse>("/api/demo/readiness", {
      headers: authHeaders(),
    }),

  submitApproval: (incidentId: string, attemptId: string, decision: "approve" | "deny") =>
    fetchJson<{ incident_id: string; attempt_id: string; decision: string; state: string }>(
      `/api/incidents/${encodeURIComponent(incidentId)}/approval`,
      {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({ attempt_id: attemptId, decision }),
      }
    ),

  injectFault: (
    service: ServiceId,
    mode: string,
    options?: { delay_ms?: number; error_rate?: number; log_signature?: string }
  ) =>
    fetchJson<{ ok: boolean; service: ServiceId; mode: string; detail: string }>(
      "/api/demo/faults",
      {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({ service, mode, ...(options || {}) }),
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
