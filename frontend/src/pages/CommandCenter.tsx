import React, { useEffect, useState } from "react";
import { motion } from "framer-motion";
import {
  Activity,
  AlertTriangle,
  Brain,
  CheckCircle2,
  Clock,
  Cpu,
  Database,
  Flame,
  Lock,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Unlock,
  UploadCloud,
  Zap,
} from "lucide-react";
import { Line, LineChart, ResponsiveContainer } from "recharts";
import { api, getStoredToken, setStoredToken, type DemoReadinessResponse } from "../services/api";
import type {
  EventRecord,
  Incident,
  IncidentDetailResponse,
  IncidentState,
  KpiHistoryPoint,
  ServiceId,
  StatsResponse,
  Telemetry,
  TelemetryHistoryPoint,
} from "../types/api";
import { ApprovalCard } from "../components/ApprovalCard";
import { IncidentStateBadge, SourceBadge } from "../components/StatusBadge";
import { TopologyView } from "../components/TopologyView";

interface Props {
  services: Telemetry[];
  telemetryHistory: Record<ServiceId, TelemetryHistoryPoint[]>;
  kpiHistory: KpiHistoryPoint[];
  incidents: Incident[];
  selectedDetail: IncidentDetailResponse | null;
  stats: StatsResponse | null;
  events: EventRecord[];
  onRefresh: () => void;
  onNavigate: (tab: string) => void;
}

function formatEventDetail(ev: EventRecord): string {
  const d = (ev.detail || {}) as Record<string, unknown>;
  if (ev.type === "state_transition") {
    const det =
      typeof d.detail === "string"
        ? d.detail
        : d.detail && typeof d.detail === "object"
        ? JSON.stringify(d.detail)
        : "";
    return `${String(d.from ?? "?")} → ${String(d.to ?? "?")}${det ? ` · ${det}` : ""}`;
  }
  if (ev.type === "intelligence_routed") {
    return `${String(d.selected_model ?? "model")} (${String(d.source_enum ?? "?")}, ${Number(
      d.inference_duration_ms ?? 0
    ).toFixed(1)}ms) · ${String(d.reason ?? "")}`;
  }
  if (ev.type === "memory_lookup") {
    const sim =
      d.similarity_score !== null && d.similarity_score !== undefined
        ? ` sim=${Number(d.similarity_score).toFixed(3)}`
        : "";
    return `tier=${String(d.tier ?? "miss")}${sim} · ${String(d.reason ?? "")}`;
  }
  if (ev.type === "cache_promoted" || ev.type === "negative_memory_recorded") {
    return `${String(d.action_key ?? "")} (trust=${String(d.trust_score ?? "?")}, fp=${String(
      d.fingerprint ?? ""
    ).slice(0, 10)})`;
  }
  if (ev.type === "policy_evaluated") {
    const act = (d.action || {}) as Record<string, unknown>;
    return `${d.allowed ? "ALLOWED" : "DENIED"} ${String(act.type ?? "")}(${String(
      act.service ?? ""
    )}) · ${String(d.reason ?? "")}`;
  }
  if (ev.type === "verification_completed") {
    return String(d.reason ?? JSON.stringify(d));
  }
  if (ev.type === "action_executed" || ev.type === "fault_injected") {
    return `${String(d.service ?? "")} ${String(d.mode ?? "")} · ${String(
      d.detail ?? JSON.stringify(d)
    )}`.trim();
  }
  if (ev.type === "incident_detected") {
    const trig = d.trigger ? ` · via ${String(d.trigger)}` : "";
    return `${String(d.root_service ?? "")} · ${String(d.symptom ?? "")} (fp=${String(
      d.fingerprint ?? ""
    ).slice(0, 10)})${trig}`;
  }
  if (ev.type === "docker_event_detected") {
    return `Docker ${String(d.action ?? "event")} on ${String(d.service ?? "")} (running=${String(
      d.container_running ?? false
    )}, health=${String(d.health ?? "down")})`;
  }
  if (ev.type === "recovery_latency_breakdown") {
    return `Total ${(Number(d.total_recovery_ms ?? 0) / 1000).toFixed(2)}s (detect=${Number(
      d.detection_ms ?? 0
    ).toFixed(0)}ms, rca=${Number(d.rca_ms ?? 0).toFixed(1)}ms, exec=${Number(
      d.execution_ms ?? 0
    ).toFixed(0)}ms, verify=${Number(d.verification_ms ?? 0).toFixed(0)}ms, profile=${String(
      d.verification_profile ?? "standard"
    )})`;
  }
  if (
    ev.type === "post_recovery_monitoring" ||
    ev.type === "post_recovery_confirmed" ||
    ev.type === "post_recovery_relapse_detected"
  ) {
    return `Post-recovery status=${String(d.status ?? "")}${
      d.reason ? ` · ${String(d.reason)}` : ""
    }${d.window_seconds ? ` (${String(d.window_seconds)}s window)` : ""}`;
  }
  if (ev.type === "gateway_reassessed") {
    return `Gateway reassessed: ${d.probes_passed ?? 0}/${d.total_probes ?? 3} probes OK (recent=${
      d.recent_error_rate !== null && d.recent_error_rate !== undefined
        ? `${(Number(d.recent_error_rate) * 100).toFixed(1)}%`
        : "—"
    }, hist=${
      d.historical_error_rate !== null && d.historical_error_rate !== undefined
        ? `${(Number(d.historical_error_rate) * 100).toFixed(1)}%`
        : "—"
    })`;
  }
  return typeof d.message === "string" ? d.message : JSON.stringify(d);
}

type ScenarioKey = "s1_outage" | "s2_socket" | "s3_unfamiliar" | "s4_bad_deploy";

interface ScenarioRunState {
  key: ScenarioKey;
  targetService: ServiceId;
  injectedAtMs: number;
  knownIds: string[];
  incidentId: string | null;
  status:
    | "Ready"
    | "Injecting"
    | "Detecting"
    | "Diagnosing"
    | "Recovering"
    | "Verifying"
    | "Awaiting Approval"
    | "Resolved"
    | "Escalated";
  finalDurationMs: number | null;
}

function mapIncidentStateToLabel(state: IncidentState): ScenarioRunState["status"] {
  switch (state) {
    case "DETECTED":
      return "Detecting";
    case "INVESTIGATING":
      return "Diagnosing";
    case "AWAITING_APPROVAL":
      return "Awaiting Approval";
    case "EXECUTING":
      return "Recovering";
    case "VERIFYING":
      return "Verifying";
    case "RESOLVED":
      return "Resolved";
    case "ESCALATED":
    case "RECOVERY_FAILED":
    default:
      return "Escalated";
  }
}

export function CommandCenter({
  services,
  kpiHistory,
  incidents,
  selectedDetail,
  stats,
  events,
  onRefresh,
  onNavigate,
}: Props) {
  const [faultBusy, setFaultBusy] = useState(false);
  const [faultMsg, setFaultMsg] = useState<string | null>(null);
  const [faultIsError, setFaultIsError] = useState(false);
  const [tokenInput, setTokenInput] = useState(() => getStoredToken());
  const [authStatus, setAuthStatus] = useState<"checking" | "authorized" | "unauthorized">("checking");
  const [authBusy, setAuthBusy] = useState(false);
  const [readiness, setReadiness] = useState<DemoReadinessResponse | null>(null);
  const [activeScenario, setActiveScenario] = useState<ScenarioRunState | null>(null);
  const [scenarioDetail, setScenarioDetail] = useState<IncidentDetailResponse | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [eventFilter, setEventFilter] = useState<"all" | "selected">("all");

  useEffect(() => {
    let cancelled = false;
    const checkReadiness = async () => {
      try {
        const r = await api.getDemoReadiness();
        if (!cancelled) {
          setReadiness(r);
          setAuthStatus(r.operator_authorized ? "authorized" : "unauthorized");
        }
      } catch {
        // ignore transient polling failure
      }
    };
    void checkReadiness();
    const t = window.setInterval(() => {
      void checkReadiness();
    }, 1500);
    return () => {
      cancelled = true;
      window.clearInterval(t);
    };
  }, [incidents.length]);

  useEffect(() => {
    if (
      !activeScenario ||
      activeScenario.status === "Resolved" ||
      activeScenario.status === "Escalated" ||
      activeScenario.status === "Ready"
    ) {
      return;
    }
    const timer = window.setInterval(() => setNowMs(Date.now()), 100);
    return () => window.clearInterval(timer);
  }, [activeScenario]);

  useEffect(() => {
    if (!activeScenario) return;
    let incId = activeScenario.incidentId;
    if (!incId) {
      const match = incidents.find(
        (i) =>
          !activeScenario.knownIds.includes(i.id) &&
          i.root_service === activeScenario.targetService
      );
      if (match) incId = match.id;
    }
    if (!incId) return;

    const matchedInc = incidents.find((i) => i.id === incId);
    if (matchedInc) {
      const mapped = mapIncidentStateToLabel(matchedInc.state);
      const isTerminal = mapped === "Resolved" || mapped === "Escalated";
      if (
        activeScenario.incidentId !== incId ||
        activeScenario.status !== mapped ||
        (isTerminal && activeScenario.finalDurationMs === null)
      ) {
        setActiveScenario((prev) =>
          prev
            ? {
                ...prev,
                incidentId: incId,
                status: mapped,
                finalDurationMs:
                  isTerminal && prev.finalDurationMs === null
                    ? Date.now() - prev.injectedAtMs
                    : prev.finalDurationMs,
              }
            : null
        );
      }
    }

    let cancelled = false;
    void api
      .getIncidentDetail(incId)
      .then((det) => {
        if (!cancelled) {
          setScenarioDetail(det);
          if (
            det.latency_breakdown?.total_recovery_ms &&
            (det.incident.state === "RESOLVED" || det.incident.state === "ESCALATED")
          ) {
            setActiveScenario((prev) =>
              prev && prev.incidentId === incId
                ? { ...prev, finalDurationMs: Date.now() - prev.injectedAtMs }
                : prev
            );
          }
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [activeScenario, incidents]);

  const activeIncident =
    incidents.find((i) => i.state !== "RESOLVED" && i.state !== "ESCALATED") || null;

  const latestEscalated = incidents[0]?.state === "ESCALATED" ? incidents[0] : null;
  const pendingAttempt =
    selectedDetail?.attempts.find((a) => a.approval === "pending") || null;

  const l1Total = (stats?.l1_hits || 0) + (stats?.l1_misses || 0);
  const l1RateNum = l1Total > 0 ? ((stats?.l1_hits || 0) / l1Total) * 100 : null;
  const l1Rate = l1RateNum !== null ? `${l1RateNum.toFixed(0)}%` : "—";
  const l2Total = (stats?.l2_hits || 0) + (stats?.l2_misses || 0);
  const l2Rate = l2Total > 0 ? `${(((stats?.l2_hits || 0) / l2Total) * 100).toFixed(0)}%` : "—";
  const mttrText =
    stats?.mttr_ms !== null && stats?.mttr_ms !== undefined
      ? `${(stats.mttr_ms / 1000).toFixed(1)}s`
      : "—";
  const successRateText =
    stats?.verified_success_rate !== null && stats?.verified_success_rate !== undefined
      ? `${(stats.verified_success_rate * 100).toFixed(0)}%`
      : "—";

  const handleSaveToken = async () => {
    const clean = tokenInput.trim();
    if (!clean) {
      setStoredToken("");
      setAuthStatus("unauthorized");
      setFaultIsError(true);
      setFaultMsg("Enter the APPROVAL_TOKEN from your .env file before saving.");
      return;
    }
    setAuthBusy(true);
    setFaultMsg(null);
    setFaultIsError(false);
    setStoredToken(clean);
    try {
      await api.verifyAuth();
      setAuthStatus("authorized");
      setFaultIsError(false);
      setFaultMsg("Operator token verified and stored for this origin.");
      setReadiness(await api.getDemoReadiness());
    } catch (err) {
      setStoredToken("");
      setAuthStatus("unauthorized");
      setFaultIsError(true);
      const msg = err instanceof Error ? err.message : "Authorization failed";
      setFaultMsg(`Authentication rejected (HTTP 403): ${msg}`);
    } finally {
      setAuthBusy(false);
    }
  };

  const handleClearToken = async () => {
    setStoredToken("");
    setTokenInput("");
    setAuthStatus("unauthorized");
    setFaultIsError(false);
    setFaultMsg("Operator token cleared from browser storage.");
    try {
      setReadiness(await api.getDemoReadiness());
    } catch {
      // ignore
    }
  };

  const triggerScenario = async (
    key: ScenarioKey,
    service: ServiceId,
    mode: string,
    options?: { delay_ms?: number; error_rate?: number; log_signature?: string }
  ) => {
    setFaultBusy(true);
    setFaultMsg(null);
    setFaultIsError(false);
    const knownIds = incidents.map((i) => i.id);
    const startedAt = Date.now();
    setNowMs(startedAt);
    setScenarioDetail(null);
    setActiveScenario({
      key,
      targetService: service,
      injectedAtMs: startedAt,
      knownIds,
      incidentId: null,
      status: "Injecting",
      finalDurationMs: null,
    });
    try {
      const res = await api.injectFault(service, mode, options);
      setFaultMsg(res.detail);
      setActiveScenario((prev) => (prev ? { ...prev, status: "Detecting" } : null));
      onRefresh();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Fault action failed";
      const isAuthErr =
        msg.toLowerCase().includes("token") || msg.includes("403") || msg.includes("401");
      if (isAuthErr) setAuthStatus("unauthorized");
      setFaultIsError(true);
      setFaultMsg(
        isAuthErr
          ? `Unauthorized (HTTP 403): ${msg} — Paste APPROVAL_TOKEN and click Save.`
          : msg
      );
      setActiveScenario(null);
    } finally {
      setFaultBusy(false);
    }
  };

  const resetAllServices = async () => {
    setFaultBusy(true);
    setFaultMsg(null);
    setFaultIsError(false);
    try {
      await api.injectFault("inventory", "clear");
      await api.injectFault("orders", "clear");
      await api.injectFault("gateway", "clear");
      setActiveScenario(null);
      setScenarioDetail(null);
      setFaultMsg("All demo services reset cleanly to healthy baseline (v1).");
      onRefresh();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Reset failed";
      const isAuthErr =
        msg.toLowerCase().includes("token") || msg.includes("403") || msg.includes("401");
      if (isAuthErr) setAuthStatus("unauthorized");
      setFaultIsError(true);
      setFaultMsg(msg);
    } finally {
      setFaultBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      {latestEscalated && (
        <div className="rounded-xl bg-[#FF4057]/10 border border-[#FF4057]/40 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 text-xs text-[#F5F5F5]">
            <AlertTriangle className="w-4 h-4 text-[#FF4057] shrink-0" />
            <span>
              <strong className="text-[#FF4057]">Escalated Incident Attention:</strong>{" "}
              <span className="font-mono text-[#00D9FF]">#{latestEscalated.id.slice(0, 8)}</span> (
              {latestEscalated.root_service} · {latestEscalated.symptom}). Negative memory or policy guardrails blocked repeat automation.
            </span>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("incidents")}
            className="text-xs font-mono font-semibold text-[#FF4057] hover:underline"
          >
            Inspect Timeline →
          </button>
        </div>
      )}

      {/* Demo Readiness Strip */}
      <div className="sl-card px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
          <span className="text-xs font-semibold text-[#F5F5F5] flex items-center gap-1.5">
            <ShieldCheck className="w-4 h-4 text-[#00D9FF]" />
            Demo Readiness Telemetry
          </span>
          <span
            className={`text-[11px] font-mono px-2 py-0.5 rounded border ${
              readiness?.overall_ready
                ? "bg-[#00E59B]/10 text-[#00E59B] border-[#00E59B]/35"
                : "bg-[#FFB020]/10 text-[#FFB020] border-[#FFB020]/35"
            }`}
          >
            {readiness?.overall_ready
              ? "READY FOR LIVE DEMO"
              : readiness?.blockers?.[0] || "CHECKING READINESS..."}
          </span>
        </div>
        <div className="flex flex-wrap gap-1.5 text-[11px]">
          <ReadinessBadge
            ok={Boolean(readiness?.all_containers_running)}
            label={`Containers ${
              readiness ? Object.values(readiness.containers).filter(Boolean).length : 0
            }/3 Up`}
          />
          <ReadinessBadge
            ok={Boolean(readiness?.fresh_probe_ok)}
            label={
              readiness?.fresh_probe_ok
                ? `Probe /work ${readiness.fresh_probe_latency_ms.toFixed(0)}ms`
                : "Probe /work Failing"
            }
          />
          <ReadinessBadge
            ok={(readiness?.active_incidents ?? 0) === 0}
            label={`Conflicts: ${readiness?.active_incidents ?? 0}`}
          />
          <ReadinessBadge
            ok={(readiness?.max_cooldown_remaining_s ?? 0) === 0}
            label={
              (readiness?.max_cooldown_remaining_s ?? 0) > 0
                ? `Cooldown ${readiness?.max_cooldown_remaining_s.toFixed(0)}s`
                : "Cooldown 0s"
            }
          />
          <ReadinessBadge
            ok={authStatus === "authorized"}
            label={authStatus === "authorized" ? "Auth Valid" : "Auth Missing"}
          />
          <ReadinessBadge
            ok={Boolean(readiness?.l1_socket_failure_ready)}
            label={readiness?.l1_socket_failure_ready ? "L1 Orders Warm" : "L1 Orders Cold"}
            advisory
          />
          <ReadinessBadge
            ok={Boolean(readiness?.cloud_ml_connected)}
            label={readiness?.cloud_ml_connected ? "Render ML Connected" : "Render Local Fallback"}
            advisory
          />
          <ReadinessBadge
            ok={Boolean(readiness?.gemini_available)}
            label={
              readiness?.gemini_available
                ? "Gemini Ready"
                : `Gemini (${readiness?.gemini_status || "Fallback"})`
            }
            advisory
          />
        </div>
      </div>

      {/* KPI Row with Live Sparklines */}
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
        <KpiCard
          label="Infrastructure Health"
          value={
            services.length === 0
              ? "Waiting"
              : (stats?.unhealthy_services || 0) === 0
              ? "Healthy"
              : `${stats?.unhealthy_services} Degraded`
          }
          sub={`${stats?.healthy_services || 0}/${services.length || 3} recent healthy`}
          icon={<Activity className="w-4 h-4 text-[#00D9FF]" />}
          accentColor="#00D9FF"
          valueClass={(stats?.unhealthy_services || 0) > 0 ? "text-[#FF4057]" : "text-[#00E59B]"}
          sparkData={kpiHistory.map((k) => ({ v: k.healthy_services }))}
        />
        <KpiCard
          label="Active Incidents"
          value={`${stats?.active_incidents ?? 0}`}
          sub={`${stats?.resolved ?? 0} resolved · ${stats?.escalated ?? 0} escalated`}
          icon={<Flame className="w-4 h-4 text-[#FFB020]" />}
          accentColor="#FFB020"
          valueClass={(stats?.active_incidents ?? 0) > 0 ? "text-[#FF4057]" : "text-[#F5F5F5]"}
          sparkData={kpiHistory.map((k) => ({ v: k.active_incidents }))}
        />
        <KpiCard
          label="Mean Time to Recover"
          value={mttrText}
          sub="Verified end-to-end"
          icon={<Clock className="w-4 h-4 text-[#00D9FF]" />}
          accentColor="#00D9FF"
          sparkData={kpiHistory
            .filter((k) => k.mttr_s !== null)
            .map((k) => ({ v: k.mttr_s as number }))}
        />
        <KpiCard
          label="Memory Hit Rate"
          value={`L1 ${l1Rate}`}
          sub={`L2 ${l2Rate} (${stats?.l1_hits || 0} L1 / ${stats?.l2_hits || 0} L2)`}
          icon={<Database className="w-4 h-4 text-[#00E59B]" />}
          accentColor="#00E59B"
          sparkData={kpiHistory
            .filter((k) => k.l1_hit_rate_pct !== null)
            .map((k) => ({ v: k.l1_hit_rate_pct as number }))}
        />
        <KpiCard
          label="LLM Invocations"
          value={`${stats?.llm_calls ?? 0}`}
          sub={`${stats?.llm_calls_avoided ?? 0} avoided via cache`}
          icon={<Brain className="w-4 h-4 text-[#A78BFA]" />}
          accentColor="#A78BFA"
          sparkData={kpiHistory.map((k) => ({ v: k.llm_calls }))}
        />
        <KpiCard
          label="Verified Recovery"
          value={successRateText}
          sub={`Policy: ${stats?.promotion_policy || "mvp"}`}
          icon={<ShieldCheck className="w-4 h-4 text-[#00E59B]" />}
          accentColor="#00E59B"
          valueClass="text-[#00E59B]"
          sparkData={kpiHistory
            .filter((k) => k.verified_rate_pct !== null)
            .map((k) => ({ v: k.verified_rate_pct as number }))}
        />
      </div>

      {/* Live Interactive Topology */}
      <div className="sl-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-[#F5F5F5]">
              Live Service Dependency Topology
            </h2>
            <p className="text-xs text-[#858585]">
              Interactive Gateway → Orders → Inventory mesh · Click any node to inspect evidence and recent vs. 30s metrics
            </p>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("infrastructure")}
            className="text-xs font-mono text-[#00D9FF] hover:underline"
          >
            Infrastructure Telemetry →
          </button>
        </div>
        <TopologyView
          services={services}
          activeIncident={activeIncident}
          selectedDetail={selectedDetail}
          compact
        />
      </div>

      {/* Live 7-Stage Incident Lifecycle Bar */}
      <LifecycleStepper detail={selectedDetail} />

      {/* Active Investigation + Demo Fault Controls */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <div className="xl:col-span-2 sl-card p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[#F5F5F5]">
              Active Investigation &amp; Recovery Telemetry
            </h2>
            {selectedDetail?.incident && (
              <IncidentStateBadge state={selectedDetail.incident.state} />
            )}
          </div>

          {selectedDetail ? (
            <div className="space-y-3">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
                <div className="sl-surface-well p-3">
                  <div className="text-[#858585] text-[10px] uppercase">Root Service</div>
                  <div className="font-semibold text-[#F5F5F5] mt-0.5 capitalize">
                    {selectedDetail.incident.root_service}
                  </div>
                </div>
                <div className="sl-surface-well p-3">
                  <div className="text-[#858585] text-[10px] uppercase">Symptom</div>
                  <div className="font-mono text-[#FFB020] mt-0.5">
                    {selectedDetail.incident.symptom}
                  </div>
                </div>
                <div className="sl-surface-well p-3">
                  <div className="text-[#858585] text-[10px] uppercase">Intelligence</div>
                  <div className="mt-1">
                    {selectedDetail.plan ? (
                      <SourceBadge source={selectedDetail.plan.source} />
                    ) : (
                      <span className="text-[#858585] font-mono">Pending</span>
                    )}
                  </div>
                </div>
                <div className="sl-surface-well p-3">
                  <div className="text-[#858585] text-[10px] uppercase">RCA Duration</div>
                  <div className="font-mono text-[#00D9FF] mt-0.5">
                    {selectedDetail.routing
                      ? `${selectedDetail.routing.inference_duration_ms.toFixed(1)} ms`
                      : "—"}
                  </div>
                </div>
              </div>

              {selectedDetail.routing && (
                <div className="text-xs sl-surface-well p-3 text-[#F5F5F5]/90">
                  <span className="font-mono text-[#A78BFA] font-semibold">
                    {selectedDetail.routing.selected_model}:
                  </span>{" "}
                  {selectedDetail.routing.reason}
                </div>
              )}

              {selectedDetail.latency_breakdown && (
                <motion.div
                  initial={{ opacity: 0.7, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.25 }}
                  className="sl-surface-well p-3.5 space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs font-semibold text-[#F5F5F5] flex items-center gap-1.5">
                      <Clock className="w-3.5 h-3.5 text-[#00D9FF]" />
                      Recovery Latency Breakdown
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
                      <span className="px-2 py-0.5 rounded bg-[#00D9FF]/12 text-[#00D9FF] border border-[#00D9FF]/35 uppercase">
                        {selectedDetail.latency_breakdown.verification_profile} profile
                      </span>
                      <span className="px-2 py-0.5 rounded bg-[#101010] text-[#858585] border border-[#202020]">
                        {selectedDetail.latency_breakdown.trigger}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded border ${
                          selectedDetail.latency_breakdown.post_recovery_status === "relapsed"
                            ? "bg-[#FF4057]/12 text-[#FF4057] border-[#FF4057]/35"
                            : selectedDetail.latency_breakdown.post_recovery_status === "sustained"
                            ? "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35"
                            : "bg-[#FFB020]/12 text-[#FFB020] border-[#FFB020]/35"
                        }`}
                      >
                        Post-Recovery: {selectedDetail.latency_breakdown.post_recovery_status}
                      </span>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-xs">
                    <MetricBox
                      label="Detection"
                      value={`${selectedDetail.latency_breakdown.detection_ms.toFixed(0)}ms`}
                    />
                    <MetricBox
                      label="RCA / Route"
                      value={`${selectedDetail.latency_breakdown.rca_ms.toFixed(1)}ms`}
                    />
                    <MetricBox
                      label="Execution"
                      value={`${selectedDetail.latency_breakdown.execution_ms.toFixed(0)}ms`}
                    />
                    <MetricBox
                      label="Verification"
                      value={`${(selectedDetail.latency_breakdown.verification_ms / 1000).toFixed(2)}s`}
                    />
                    <MetricBox
                      label="Total Recovery"
                      value={`${(selectedDetail.latency_breakdown.total_recovery_ms / 1000).toFixed(2)}s`}
                      highlight="#00E59B"
                    />
                    <MetricBox
                      label="Intelligence"
                      value={selectedDetail.latency_breakdown.intelligence_source}
                      highlight="#A78BFA"
                    />
                    <MetricBox
                      label="LLM Avoided"
                      value={`${selectedDetail.latency_breakdown.llm_calls_avoided} (${selectedDetail.latency_breakdown.llm_calls} used)`}
                      highlight="#00D9FF"
                    />
                  </div>
                </motion.div>
              )}

              {pendingAttempt && selectedDetail.incident.state === "AWAITING_APPROVAL" && (
                <ApprovalCard
                  incident={selectedDetail.incident}
                  attempt={pendingAttempt}
                  plan={selectedDetail.plan}
                  onDecided={onRefresh}
                />
              )}

              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => onNavigate("incidents")}
                  className="text-xs font-mono text-[#00D9FF] hover:underline"
                >
                  Inspect Full Causal Graph &amp; Timeline →
                </button>
              </div>
            </div>
          ) : (
            <div className="sl-surface-well p-8 text-center text-xs text-[#858585]">
              <CheckCircle2 className="w-6 h-6 text-[#00E59B] mx-auto mb-2" />
              No incidents recorded yet. System is monitoring live service telemetry.
            </div>
          )}
        </div>

        {/* Redesigned Demo Fault Controls */}
        <div className="sl-card p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
              <Zap className="w-4 h-4 text-[#FFB020]" />
              Demo Fault Controls
            </h2>
            <span
              className={`inline-flex items-center gap-1 text-[10px] font-mono font-semibold px-2 py-0.5 rounded border ${
                authStatus === "authorized"
                  ? "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35"
                  : "bg-[#FFB020]/12 text-[#FFB020] border-[#FFB020]/35"
              }`}
            >
              {authStatus === "authorized" ? (
                <>
                  <Unlock className="w-3 h-3" /> AUTHORIZED
                </>
              ) : (
                <>
                  <Lock className="w-3 h-3" /> UNAUTHORIZED
                </>
              )}
            </span>
          </div>

          <div className="sl-surface-well p-2.5 space-y-1.5">
            <div className="flex items-center justify-between text-[11px] text-[#858585]">
              <span>Operator Token (.env APPROVAL_TOKEN)</span>
              {authStatus === "authorized" && (
                <button
                  type="button"
                  onClick={() => void handleClearToken()}
                  className="text-[#FF4057] hover:underline font-mono text-[10px]"
                >
                  Clear Token
                </button>
              )}
            </div>
            <div className="flex gap-1.5">
              <input
                type="password"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                placeholder={
                  authStatus === "authorized"
                    ? "Authorized token active (paste to replace)"
                    : "Paste APPROVAL_TOKEN..."
                }
                className="flex-1 min-w-0 rounded bg-[#090909] border border-[#262626] px-2.5 py-1 text-[11px] font-mono text-[#F5F5F5] focus:outline-none focus:border-[#00D9FF]"
              />
              <button
                type="button"
                disabled={authBusy}
                onClick={() => void handleSaveToken()}
                className="px-3 py-1 rounded bg-[#00D9FF] hover:bg-[#00D9FF]/90 text-black disabled:opacity-50 text-[11px] font-semibold shrink-0"
              >
                {authBusy ? "..." : "Save"}
              </button>
            </div>
            <p className="text-[10px] text-[#858585] leading-snug">
              Origin-scoped <code className="text-[#F5F5F5]">localStorage</code> · Validated via{" "}
              <code className="text-[#00D9FF]">/api/auth/verify</code>
            </p>
          </div>

          {(() => {
            const scenarioActive = Boolean(activeIncident);
            const invCooldown = readiness?.cooldowns?.inventory ?? 0;
            const ordCooldown = readiness?.cooldowns?.orders ?? 0;
            const disabledBase = faultBusy || authStatus !== "authorized" || scenarioActive;
            const l1Action = readiness?.l1_cached_action;

            return (
              <div className="grid grid-cols-1 gap-2">
                <ScenarioButton
                  icon={<Cpu className="w-3.5 h-3.5 text-[#00D9FF]" />}
                  title="Scenario 1 — Live Container Outage"
                  subtitle="Docker stop Inventory · Event detection + deterministic restart"
                  disabled={disabledBase || invCooldown > 0 || !readiness?.containers?.inventory}
                  cooldownSec={invCooldown}
                  active={activeScenario?.key === "s1_outage"}
                  onClick={() => void triggerScenario("s1_outage", "inventory", "outage")}
                />
                <ScenarioButton
                  icon={<Database className="w-3.5 h-3.5 text-[#00E59B]" />}
                  title="Scenario 2 — Repeated Orders Socket Failure"
                  subtitle={
                    readiness?.l1_socket_failure_ready && l1Action?.type
                      ? `Cached: ${l1Action.type}(${l1Action.service}) · ${(
                          readiness.l1_cached_root_cause || ""
                        ).slice(0, 44)}`
                      : "Reproducible Orders socket_failure · L1/L2 memory reuse"
                  }
                  disabled={disabledBase || ordCooldown > 0 || !readiness?.containers?.orders}
                  cooldownSec={ordCooldown}
                  active={activeScenario?.key === "s2_socket"}
                  onClick={() =>
                    void triggerScenario("s2_socket", "orders", "socket_failure", {
                      error_rate: 0.95,
                      log_signature: "socket_connection_failed",
                    })
                  }
                />
                <ScenarioButton
                  icon={<Sparkles className="w-3.5 h-3.5 text-[#A78BFA]" />}
                  title="Scenario 3 — Unfamiliar Infrastructure Failure"
                  subtitle="Inject novel fault · RF abstention → Gemini + Adaption"
                  disabled={disabledBase || ordCooldown > 0 || !readiness?.containers?.orders}
                  cooldownSec={ordCooldown}
                  active={activeScenario?.key === "s3_unfamiliar"}
                  onClick={() =>
                    void triggerScenario("s3_unfamiliar", "orders", "ambiguous_fault", {
                      delay_ms: 250,
                      error_rate: 0.95,
                      log_signature: `unfamiliar_demo_${Math.floor(Date.now() / 1000)}`,
                    })
                  }
                />
                <ScenarioButton
                  icon={<UploadCloud className="w-3.5 h-3.5 text-[#FFB020]" />}
                  title="Scenario 4 — Faulty Deployment"
                  subtitle="Deploy Orders v2 · Human-approved rollback & version check"
                  disabled={disabledBase || ordCooldown > 0 || !readiness?.containers?.orders}
                  cooldownSec={ordCooldown}
                  active={activeScenario?.key === "s4_bad_deploy"}
                  onClick={() => void triggerScenario("s4_bad_deploy", "orders", "bad_deploy_v2")}
                />
                <button
                  type="button"
                  disabled={faultBusy || authStatus !== "authorized"}
                  onClick={() => void resetAllServices()}
                  className="w-full flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-[#101010] hover:bg-[#161616] disabled:opacity-45 border border-[#262626] text-[#00D9FF] transition-colors"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  Reset All Demo Services
                </button>
              </div>
            );
          })()}

          {activeScenario && (
            <div className="sl-surface-well border-[#00D9FF]/35 p-3 space-y-2 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[#00D9FF]">Live Scenario Telemetry</span>
                <span className="px-2 py-0.5 rounded bg-[#101010] border border-[#262626] text-[#F5F5F5] font-mono text-[10px]">
                  {activeScenario.status}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-1.5 text-[11px]">
                <div>
                  <span className="text-[#858585]">Timer:</span>{" "}
                  <span className="font-mono text-[#00E59B]">
                    {(
                      (activeScenario.finalDurationMs !== null
                        ? activeScenario.finalDurationMs
                        : Math.max(0, nowMs - activeScenario.injectedAtMs)) / 1000
                    ).toFixed(1)}
                    s
                  </span>
                </div>
                <div>
                  <span className="text-[#858585]">Incident:</span>{" "}
                  <span className="font-mono text-[#F5F5F5]">
                    {activeScenario.incidentId
                      ? `#${activeScenario.incidentId.slice(0, 8)}`
                      : "Pending"}
                  </span>
                </div>
                <div className="col-span-2 truncate">
                  <span className="text-[#858585]">Source:</span>{" "}
                  <span className="font-mono text-[#A78BFA]">
                    {scenarioDetail?.routing?.selected_model || "Pending"}
                  </span>
                </div>
                <div>
                  <span className="text-[#858585]">Action:</span>{" "}
                  <span className="font-mono text-[#F5F5F5]">
                    {scenarioDetail?.plan
                      ? `${scenarioDetail.plan.action.type}(${scenarioDetail.plan.action.service}${
                          scenarioDetail.plan.action.target_version
                            ? `→${scenarioDetail.plan.action.target_version}`
                            : ""
                        })`
                      : "—"}
                  </span>
                </div>
                <div>
                  <span className="text-[#858585]">Probes:</span>{" "}
                  <span className="font-mono text-[#F5F5F5]">
                    {(() => {
                      const samples = scenarioDetail?.attempts?.[0]?.verification?.samples;
                      if (!samples) return "0/6";
                      return `${samples.filter((s) => s.ok).length}/${samples.length}`;
                    })()}
                  </span>
                </div>
                <div>
                  <span className="text-[#858585]">LLM Calls:</span>{" "}
                  <span className="font-mono text-[#F5F5F5]">
                    {scenarioDetail?.routing?.llm_used ? 1 : 0}
                  </span>
                </div>
                <div>
                  <span className="text-[#858585]">Final:</span>{" "}
                  <span className="font-mono text-[#00D9FF]">
                    {scenarioDetail?.latency_breakdown?.total_recovery_ms
                      ? `${(scenarioDetail.latency_breakdown.total_recovery_ms / 1000).toFixed(2)}s`
                      : "—"}
                  </span>
                </div>
              </div>
            </div>
          )}

          {faultMsg && (
            <div
              className={`text-xs rounded-lg p-2.5 border ${
                faultIsError
                  ? "bg-[#FF4057]/10 border-[#FF4057]/35 text-[#FF4057]"
                  : "sl-surface-well text-[#F5F5F5]"
              }`}
            >
              {faultMsg}
            </div>
          )}
        </div>
      </div>

      {/* Recent Controller Audit Events */}
      <div className="sl-card p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <h2 className="text-sm font-semibold text-[#F5F5F5]">Recent Controller Audit Events</h2>
          <div className="flex items-center gap-1.5 text-[11px] font-mono">
            <button
              type="button"
              onClick={() => setEventFilter("all")}
              className={`px-2.5 py-1 rounded border ${
                eventFilter === "all"
                  ? "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/40"
                  : "bg-[#050505] text-[#858585] border-[#202020] hover:text-[#F5F5F5]"
              }`}
            >
              All ({events.length})
            </button>
            {selectedDetail?.incident && (
              <button
                type="button"
                onClick={() => setEventFilter("selected")}
                className={`px-2.5 py-1 rounded border ${
                  eventFilter === "selected"
                    ? "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/40"
                    : "bg-[#050505] text-[#858585] border-[#202020] hover:text-[#F5F5F5]"
                }`}
              >
                #{selectedDetail.incident.id.slice(0, 8)}
              </button>
            )}
          </div>
        </div>
        {(() => {
          const filtered =
            eventFilter === "selected" && selectedDetail?.incident
              ? events.filter((e) => e.incident_id === selectedDetail.incident.id)
              : events;
          if (filtered.length === 0) {
            return <div className="text-xs text-[#858585]">No audit events recorded yet.</div>;
          }
          return (
            <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
              {filtered.slice(0, 25).map((ev) => {
                const summary = formatEventDetail(ev);
                return (
                  <div
                    key={ev.seq}
                    title={JSON.stringify(ev.detail, null, 2)}
                    className="flex items-center justify-between gap-3 text-xs sl-surface-well px-3 py-2"
                  >
                    <div className="flex items-center gap-2 flex-1 min-w-0">
                      <span className="font-mono text-[#858585] shrink-0">#{ev.seq}</span>
                      <span className="px-1.5 py-0.5 rounded bg-[#101010] border border-[#202020] text-[#00D9FF] font-mono text-[10px] shrink-0">
                        {ev.type}
                      </span>
                      {ev.incident_id && (
                        <span className="px-1.5 py-0.5 rounded bg-[#090909] border border-[#1b1b1b] text-[#858585] font-mono text-[10px] shrink-0">
                          {ev.incident_id.slice(0, 8)}
                        </span>
                      )}
                      <span className="text-[#F5F5F5]/90 truncate">{summary}</span>
                    </div>
                    <span className="font-mono text-[10px] text-[#858585] shrink-0">
                      {ev.timestamp.slice(11, 19)}Z
                    </span>
                  </div>
                );
              })}
            </div>
          );
        })()}
      </div>
    </div>
  );
}

function LifecycleStepper({ detail }: { detail: IncidentDetailResponse | null }) {
  const inc = detail?.incident;
  const lb = detail?.latency_breakdown;
  const st = inc?.state;

  const activeIdx = !inc
    ? -1
    : st === "DETECTED"
    ? 1
    : st === "INVESTIGATING"
    ? 2
    : st === "AWAITING_APPROVAL"
    ? 3
    : st === "EXECUTING"
    ? 4
    : st === "VERIFYING"
    ? 5
    : st === "RESOLVED"
    ? 6
    : 2;

  const steps = [
    { label: "DETECT", ms: lb ? `${lb.detection_ms.toFixed(0)}ms` : null },
    { label: "CORRELATE", ms: lb ? `${lb.dependency_correlation_ms.toFixed(0)}ms` : null },
    { label: "DIAGNOSE", ms: lb ? `${lb.rca_ms.toFixed(1)}ms` : null },
    { label: "AUTHORIZE", ms: lb ? `${lb.policy_ms.toFixed(1)}ms` : null },
    { label: "EXECUTE", ms: lb ? `${lb.execution_ms.toFixed(0)}ms` : null },
    { label: "VERIFY", ms: lb ? `${(lb.verification_ms / 1000).toFixed(2)}s` : null },
    {
      label: "LEARN",
      ms: lb ? `${lb.persistence_ms.toFixed(1)}ms` : null,
    },
  ];

  return (
    <div className="sl-card p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs font-semibold text-[#F5F5F5] flex items-center gap-2">
          Autonomous Recovery Lifecycle
          {inc && <span className="font-mono text-[11px] text-[#858585]">#{inc.id.slice(0, 8)}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
          {lb ? (
            <>
              <span className="text-[#00E59B]">
                Initial Verified: {(lb.total_recovery_ms / 1000).toFixed(2)}s
              </span>
              <span className="text-[#202020]">|</span>
              <span
                className={
                  lb.post_recovery_status === "relapsed"
                    ? "text-[#FF4057]"
                    : lb.post_recovery_status === "sustained"
                    ? "text-[#00E59B]"
                    : "text-[#FFB020]"
                }
              >
                Sustained Confirmation:{" "}
                {lb.sustained_confirmation_ms
                  ? `${(lb.sustained_confirmation_ms / 1000).toFixed(1)}s (${lb.post_recovery_status})`
                  : lb.post_recovery_status}
              </span>
            </>
          ) : (
            <span className="text-[#858585]">Awaiting active lifecycle metrics</span>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2">
        {steps.map((s, idx) => {
          const isDone = inc && (st === "RESOLVED" || idx < activeIdx);
          const isCurrent = inc && st !== "RESOLVED" && st !== "ESCALATED" && idx === activeIdx;
          const isErr = inc && (st === "ESCALATED" || st === "RECOVERY_FAILED") && idx === activeIdx;

          return (
            <div
              key={s.label}
              className={`rounded-lg px-2.5 py-2 border transition-colors ${
                isErr
                  ? "bg-[#FF4057]/12 border-[#FF4057]/45"
                  : isCurrent
                  ? "bg-[#00D9FF]/12 border-[#00D9FF]/50"
                  : isDone
                  ? "bg-[#00E59B]/8 border-[#00E59B]/30"
                  : "bg-[#050505] border-[#202020]"
              }`}
            >
              <div className="flex items-center justify-between text-[10px] font-mono">
                <span
                  className={
                    isErr
                      ? "text-[#FF4057] font-semibold"
                      : isCurrent
                      ? "text-[#00D9FF] font-semibold"
                      : isDone
                      ? "text-[#00E59B] font-semibold"
                      : "text-[#858585]"
                  }
                >
                  {idx + 1}. {s.label}
                </span>
              </div>
              <div className="font-mono text-[11px] text-[#F5F5F5] mt-1">
                {s.ms || (isCurrent ? "Active" : isDone ? "OK" : "—")}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function MetricBox({
  label,
  value,
  highlight = "#F5F5F5",
}: {
  label: string;
  value: string;
  highlight?: string;
}) {
  return (
    <div className="rounded bg-[#090909] px-2.5 py-2 border border-[#202020]">
      <div className="text-[10px] text-[#858585]">{label}</div>
      <div className="font-mono text-xs mt-0.5 truncate" style={{ color: highlight }}>
        {value}
      </div>
    </div>
  );
}

function KpiCard({
  label,
  value,
  sub,
  icon,
  accentColor,
  valueClass = "text-[#F5F5F5]",
  sparkData,
}: {
  label: string;
  value: string;
  sub: string;
  icon: React.ReactNode;
  accentColor: string;
  valueClass?: string;
  sparkData: Array<{ v: number }>;
}) {
  return (
    <div className="sl-card p-4 flex flex-col justify-between">
      <div>
        <div className="flex items-center justify-between text-[11px] text-[#858585]">
          <span className="truncate">{label}</span>
          {icon}
        </div>
        <div className={`text-lg font-semibold font-mono mt-1.5 ${valueClass}`}>{value}</div>
        <div className="text-[10px] text-[#858585] mt-0.5 truncate">{sub}</div>
      </div>

      <div className="h-7 mt-2.5">
        {sparkData.length >= 2 ? (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={sparkData}>
              <Line
                type="monotone"
                dataKey="v"
                stroke={accentColor}
                strokeWidth={1.6}
                dot={false}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        ) : (
          <div className="h-full flex items-end text-[9px] font-mono text-[#858585]/70">
            Sampling live trend...
          </div>
        )}
      </div>
    </div>
  );
}

function ReadinessBadge({
  ok,
  label,
  advisory = false,
}: {
  ok: boolean;
  label: string;
  advisory?: boolean;
}) {
  const cls = ok
    ? "bg-[#00E59B]/10 text-[#00E59B] border-[#00E59B]/30"
    : advisory
    ? "bg-[#101010] text-[#858585] border-[#202020]"
    : "bg-[#FFB020]/10 text-[#FFB020] border-[#FFB020]/35";
  return <span className={`px-2 py-0.5 rounded border font-mono ${cls}`}>{label}</span>;
}

function ScenarioButton({
  icon,
  title,
  subtitle,
  disabled,
  cooldownSec,
  active,
  onClick,
}: {
  icon: React.ReactNode;
  title: string;
  subtitle: string;
  disabled: boolean;
  cooldownSec: number;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`w-full text-left px-3 py-2.5 rounded-lg border transition-colors ${
        active
          ? "bg-[#00D9FF]/12 border-[#00D9FF]/50 text-[#F5F5F5]"
          : "bg-[#090909] hover:bg-[#101010] border-[#202020] text-[#F5F5F5] disabled:opacity-45 disabled:hover:bg-[#090909]"
      }`}
    >
      <div className="flex items-center justify-between gap-2 text-xs font-medium">
        <span className="inline-flex items-center gap-2 min-w-0">
          {icon}
          <span className="truncate">{title}</span>
        </span>
        {cooldownSec > 0 && (
          <span className="text-[10px] font-mono text-[#FFB020] shrink-0">
            Cooldown {cooldownSec.toFixed(0)}s
          </span>
        )}
      </div>
      <div className="text-[10px] text-[#858585] truncate mt-0.5 pl-5">{subtitle}</div>
    </button>
  );
}
