export type ServiceId = "gateway" | "orders" | "inventory";
export type HealthState = "up" | "down" | "unknown";
export type IncidentState =
  | "DETECTED"
  | "INVESTIGATING"
  | "AWAITING_APPROVAL"
  | "EXECUTING"
  | "VERIFYING"
  | "RECOVERY_FAILED"
  | "RESOLVED"
  | "ESCALATED";

export type PlanSource = "l1" | "l2" | "specialist" | "gemini" | "fallback";
export type ActionType = "restart" | "rollback" | "scale";

export interface Telemetry {
  schema_version: string;
  timestamp: string;
  service: ServiceId;
  version: string;
  config_revision: string;
  depends_on: ServiceId[];
  health: HealthState;
  window_seconds: number;
  requests: number;
  rps: number | null;
  p95_ms: number | null;
  error_rate: number | null;
  cpu_pct: number | null;
  memory_mb: number | null;
  log_signatures: string[];
  recent_window_seconds?: number;
  recent_requests?: number;
  recent_p95_ms?: number | null;
  recent_error_rate?: number | null;
  recent_log_signatures?: string[];
  consecutive_ok?: number;
  current_health_status?: "healthy" | "degraded" | "down";
}

export interface EvidenceItem {
  id: string;
  kind: string;
  detail: string;
}

export interface IncidentContext {
  dependency_health: Record<string, HealthState>;
  traffic_band: "low" | "normal" | "high" | "unknown";
  log_signatures: string[];
}

export interface Incident {
  id: string;
  schema_version: string;
  created_at: string;
  state: IncidentState;
  root_service: ServiceId;
  affected_services: ServiceId[];
  symptom: string;
  version: string;
  config_revision: string;
  fingerprint: string;
  evidence: EvidenceItem[];
  context: IncidentContext;
}

export interface ActionSpec {
  type: ActionType;
  service: ServiceId;
  target_version: string | null;
}

export interface Plan {
  incident_id: string;
  root_cause: string;
  evidence_ids: string[];
  source: PlanSource;
  action: ActionSpec;
  fallback: ActionSpec | null;
}

export interface RoutingDecisionMetadata {
  selected_model: string;
  model_version: string;
  reason: string;
  inference_duration_ms: number;
  historical_memory_used: boolean;
  llm_call_avoided: boolean;
  llm_used: boolean;
  tokens_used: number;
  fallback_reason: string | null;
  memory_tier: string | null;
  similarity_score: number | null;
  context_validation_reason: string | null;
  source_enum: PlanSource;
}

export interface AttemptRecord {
  id: string;
  incident_id: string;
  attempt_number: number;
  action: ActionSpec;
  source: PlanSource;
  status: string;
  approval: string;
  approval_expires_at: string | null;
  started_at: string;
  ended_at: string | null;
  execution_detail: string | null;
  verification: {
    ok: boolean;
    reason: string;
    p95_ms?: number | null;
    samples?: Array<{ probe: number; ok: boolean; latency_ms: number; error: string | null }>;
  } | null;
  routing_metadata: RoutingDecisionMetadata | null;
}

export interface EventRecord {
  seq: number;
  timestamp: string;
  incident_id: string;
  type: string;
  detail: Record<string, unknown>;
}

export interface RecoveryLatencyBreakdown {
  trigger: string;
  detection_ms: number;
  dependency_correlation_ms: number;
  memory_lookup_ms: number;
  rca_ms: number;
  policy_ms: number;
  execution_ms: number;
  readiness_ms: number;
  probe_window_ms: number;
  verification_ms: number;
  persistence_ms: number;
  service_restoration_ms: number;
  total_recovery_ms: number;
  intelligence_source: string;
  memory_tier: string | null;
  llm_calls: number;
  llm_calls_avoided: number;
  tokens_used: number;
  cloud_inference_requests: number;
  verification_profile: string;
  extended_verification: boolean;
  post_recovery_status: string;
  sustained_confirmation_ms?: number | null;
}

export interface IncidentDetailResponse {
  incident: Incident;
  plan: Plan | null;
  attempts: AttemptRecord[];
  timeline: EventRecord[];
  routing: RoutingDecisionMetadata | null;
  latency_breakdown?: RecoveryLatencyBreakdown | null;
}

export interface StatsResponse {
  l1_hits: number;
  l2_hits: number;
  llm_calls: number;
  incidents: number;
  resolved: number;
  l1_misses: number;
  l2_misses: number;
  llm_calls_avoided: number;
  active_incidents: number;
  escalated: number;
  mttr_ms: number | null;
  verified_success_rate: number | null;
  promotion_policy: string;
  benchmark_mode: string;
  healthy_services: number;
  unhealthy_services: number;
}

export interface ModelInfo {
  model_id: string;
  display_name: string;
  category: string;
  kind: "deterministic" | "trained_ml" | "similarity" | "llm" | "future_adapter";
  provider: string;
  version: string;
  input_schema: string;
  output_schema: string;
  timeout_seconds: number;
  evidence_requirements: string[];
  available: boolean;
  ready: boolean;
  readiness_detail: string;
  invocation_count: number;
  avg_latency_ms: number | null;
  last_latency_ms: number | null;
  last_executed_at: string | null;
  last_error: string | null;
  metadata?: Record<string, unknown>;
}

export interface AdaptionSnapshot {
  connection: {
    connected: boolean;
    enabled: boolean;
    reason: string;
    visible_datasets?: number;
  };
  store: {
    knowledge_origin: string;
    approved_entries: number;
    rejected_entries: number;
    retrieval_count: number;
    run_metadata: Record<string, unknown>;
    evaluation_summary: Record<string, unknown>;
  };
  max_rows: number;
}

export interface GeminiQuotaStatus {
  status: "available" | "rate_limited" | "daily_quota_exhausted" | "unconfigured" | string;
  available: boolean;
  quota_scope: string | null;
  blocked_until: string | null;
  retry_after_seconds: number | null;
  retry_delay_seconds: number | null;
  consecutive_429s: number;
  blocked_calls_skipped: number;
  last_error_code: number | null;
  last_error: string | null;
  last_checked_at: string | null;
  model: string;
}

export interface CloudMLStatus {
  configured: boolean;
  status: "connected" | "fallback" | "missing_token" | "local_only" | string;
  connected: boolean;
  endpoint: string | null;
  inference_source: string;
  request_count: number;
  success_count: number;
  fallback_count: number;
  avg_latency_ms: number | null;
  last_latency_ms: number | null;
  last_error: string | null;
  last_checked_at: string | null;
  models_ready: Record<string, boolean>;
}

export interface ModelsResponse {
  models: ModelInfo[];
  recent_decisions: Array<RoutingDecisionMetadata & { incident_id: string }>;
  adaption?: AdaptionSnapshot;
  gemini_quota?: GeminiQuotaStatus;
  cloud_ml?: CloudMLStatus;
}

export interface MemoryEntry {
  fingerprint: string;
  action_key: string;
  service: ServiceId;
  version: string;
  config_revision?: string;
  trust_score: number;
  successes: number;
  failures: number;
  last_outcome?: string;
  updated_at: string;
}

export interface MemoryValidationAudit {
  incident_id: string;
  tier: string;
  accepted: boolean;
  reason: string;
  fingerprint: string;
  action_key: string;
  trust_score: number;
}

export interface MemorySnapshot {
  policy: string;
  l1_maxsize: number;
  l1_ttl_seconds: number;
  l2_threshold: number;
  counters: Record<string, number>;
  l1_entries: MemoryEntry[];
  l3_entries: MemoryEntry[];
  recent_validations: MemoryValidationAudit[];
}

export interface BenchmarkRow {
  id: number;
  timestamp: string;
  mode: string;
  scenario: string;
  cache_tier: string;
  llm_calls: number;
  tokens_used: number;
  diagnosis_ms: number;
  recovery_ms: number;
  approval_wait_ms: number;
  attempts: number;
  verified: boolean;
  unsafe_rejected: number;
  policy: string;
}

export interface BenchmarkSummaryMode {
  sample_count: number;
  llm_calls: number;
  tokens_used: number;
  estimated_cost_usd: number;
  median_diagnosis_ms: number | null;
  diagnosis_range_ms: [number, number] | null;
  median_recovery_ms: number | null;
  recovery_range_ms: [number, number] | null;
  success_rate: number | null;
  cache_hit_rate: number | null;
}

export interface LatencyBenchmarkTrial {
  scenario: string;
  trial: number;
  incident_id: string;
  root_service: ServiceId;
  symptom: string;
  final_state: string;
  trigger: string;
  intelligence_source: string;
  memory_tier: string | null;
  verification_profile: string;
  extended_verification: boolean;
  post_recovery_status: string;
  detection_ms: number | null;
  rca_ms: number | null;
  execution_ms: number | null;
  readiness_ms: number | null;
  verification_ms: number | null;
  service_restoration_ms: number | null;
  internal_total_ms: number | null;
  wall_clock_recovery_ms: number;
  sustained_confirmation_ms: number | null;
  llm_calls: number;
  llm_calls_avoided: number;
  tokens_used: number;
  cloud_inference_requests: number;
}

export interface LatencyScenarioStats {
  trials: number;
  resolved: number;
  relapsed: number;
  wall_clock_ms: { min: number; median: number; p95: number; max: number; mean: number };
  internal_total_ms: { min: number; median: number; p95: number; max: number; mean: number };
  llm_calls_total: number;
  llm_avoided_total: number;
  tokens_total: number;
  cloud_requests_total: number;
}

export interface BenchmarkResponse {
  rows: BenchmarkRow[];
  summary: {
    modes: Record<string, BenchmarkSummaryMode>;
    pricing_assumptions: Record<string, unknown>;
    benchmark_type?: string;
    simulated_gemini?: boolean;
  } | null;
  benchmark_a_ml?: Record<string, Record<string, unknown>> | null;
  benchmark_c_adaption?: Record<string, unknown> | null;
  latency_optimization?: {
    rows: LatencyBenchmarkTrial[];
    summary: Record<string, LatencyScenarioStats>;
  } | null;
}

export interface TelemetryHistoryPoint {
  ts: string;
  label: string;
  epochMs: number;
  health: HealthState;
  current_health_status: "healthy" | "degraded" | "down";
  rps: number;
  p95_ms: number;
  recent_p95_ms: number;
  error_rate_pct: number;
  recent_error_rate_pct: number;
  cpu_pct: number;
  memory_mb: number;
}

export interface KpiHistoryPoint {
  label: string;
  healthy_services: number;
  active_incidents: number;
  mttr_s: number | null;
  l1_hit_rate_pct: number | null;
  llm_calls: number;
  verified_rate_pct: number | null;
}

export interface SettingsResponse {
  promotion_policy: string;
  benchmark_mode: string;
  demo_mode: boolean;
  adaption_enabled: boolean;
  infra_mode: string;
  gemini_configured: boolean;
  gemini_status?: string;
  gemini_quota?: GeminiQuotaStatus;
  gemini_model: string;
  l1_maxsize: number;
  l1_ttl_seconds: number;
  l2_threshold: number;
  cooldown_seconds: number;
  approval_ttl_seconds: number;
}
