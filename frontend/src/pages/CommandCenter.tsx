import React, { useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Brain,
  CheckCircle2,
  Clock,
  Database,
  Flame,
  Lock,
  RotateCcw,
  ShieldCheck,
  Unlock,
  Zap,
} from "lucide-react";
import { api, getStoredToken, setStoredToken, type DemoReadinessResponse } from "../services/api";
import type {
  EventRecord,
  Incident,
  IncidentDetailResponse,
  IncidentState,
  ServiceId,
  StatsResponse,
  Telemetry,
} from "../types/api";
import { ApprovalCard } from "../components/ApprovalCard";
import { IncidentStateBadge, SourceBadge } from "../components/StatusBadge";
import { TopologyView } from "../components/TopologyView";

interface Props {
  services: Telemetry[];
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
    const sim = d.similarity_score !== null && d.similarity_score !== undefined ? ` sim=${d.similarity_score}` : "";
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

  // Validate operator token against backend and refresh demo readiness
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
        // Ignore transient readiness errors during controller restart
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

  // Live timer for an active demo scenario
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

  // Correlate active scenario to real backend incident & detail
  useEffect(() => {
    if (!activeScenario) return;
    let incId = activeScenario.incidentId;
    if (!incId) {
      const match = incidents.find(
        (i) =>
          !activeScenario.knownIds.includes(i.id) &&
          i.root_service === activeScenario.targetService
      );
      if (match) {
        incId = match.id;
      }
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

  const latestEscalated =
    incidents[0]?.state === "ESCALATED" ? incidents[0] : null;

  const pendingAttempt =
    selectedDetail?.attempts.find((a) => a.approval === "pending") || null;

  const l1Total = (stats?.l1_hits || 0) + (stats?.l1_misses || 0);
  const l1Rate = l1Total > 0 ? `${(((stats?.l1_hits || 0) / l1Total) * 100).toFixed(0)}%` : "—";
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
      setFaultMsg("Operator token verified and saved for this browser origin.");
      const r = await api.getDemoReadiness();
      setReadiness(r);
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
      setActiveScenario((prev) =>
        prev ? { ...prev, status: "Detecting" } : null
      );
      onRefresh();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Fault action failed";
      const isAuthErr = msg.toLowerCase().includes("token") || msg.includes("403") || msg.includes("401");
      if (isAuthErr) {
        setAuthStatus("unauthorized");
      }
      setFaultIsError(true);
      setFaultMsg(
        isAuthErr
          ? `Unauthorized (HTTP 403): ${msg} — Paste a valid APPROVAL_TOKEN above and click Save.`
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
      const isAuthErr = msg.toLowerCase().includes("token") || msg.includes("403") || msg.includes("401");
      if (isAuthErr) setAuthStatus("unauthorized");
      setFaultIsError(true);
      setFaultMsg(msg);
    } finally {
      setFaultBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {latestEscalated && (
        <div className="rounded-xl bg-rose-500/10 border border-rose-500/40 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 text-xs text-rose-200">
            <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0" />
            <span>
              <strong>Escalated Incident Requires Attention:</strong>{" "}
              <span className="font-mono">{latestEscalated.id.slice(0, 8)}</span> (
              {latestEscalated.root_service} · {latestEscalated.symptom}). Negative memory or policy safeguards blocked repeat automation.
            </span>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("incidents")}
            className="text-xs font-semibold text-rose-300 hover:text-rose-200"
          >
            Inspect Timeline →
          </button>
        </div>
      )}

      {/* Demo Readiness Indicator */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
          <span className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
            <ShieldCheck className="w-4 h-4 text-cyan-400" />
            Demo Readiness Checks
          </span>
          <span
            className={`text-[11px] px-2 py-0.5 rounded font-medium border ${
              readiness?.overall_ready
                ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                : "bg-amber-500/15 text-amber-300 border-amber-500/30"
            }`}
          >
            {readiness?.overall_ready ? "All Scenarios Ready" : readiness?.blockers?.[0] || "Checking readiness..."}
          </span>
        </div>
        <div className="flex flex-wrap gap-2 text-[11px]">
          <ReadinessBadge
            ok={Boolean(readiness?.all_containers_running)}
            label={`Containers ${readiness ? Object.values(readiness.containers).filter(Boolean).length : 0}/3 Up`}
          />
          <ReadinessBadge
            ok={Boolean(readiness?.fresh_probe_ok)}
            label={
              readiness?.fresh_probe_ok
                ? `Live /work Probe ${readiness.fresh_probe_latency_ms.toFixed(0)}ms`
                : "Live Probe Failing"
            }
          />
          <ReadinessBadge
            ok={(readiness?.active_incidents ?? 0) === 0}
            label={`Active Conflicts: ${readiness?.active_incidents ?? 0}`}
          />
          <ReadinessBadge
            ok={(readiness?.max_cooldown_remaining_s ?? 0) === 0}
            label={
              (readiness?.max_cooldown_remaining_s ?? 0) > 0
                ? `Cooldown ${readiness?.max_cooldown_remaining_s.toFixed(0)}s`
                : "Cooldown Ready"
            }
          />
          <ReadinessBadge
            ok={authStatus === "authorized"}
            label={authStatus === "authorized" ? "Operator Authorized" : "Operator Unauthorized"}
          />
          <ReadinessBadge
            ok={Boolean(readiness?.l1_socket_failure_ready)}
            label={readiness?.l1_socket_failure_ready ? "L1 Cache Warm (Orders)" : "L1 Cold (Scen. 2 Builds)"}
            advisory
          />
          <ReadinessBadge
            ok={Boolean(readiness?.cloud_ml_connected)}
            label={readiness?.cloud_ml_connected ? "Render ML Connected" : "Render ML Local Fallback"}
            advisory
          />
          <ReadinessBadge
            ok={Boolean(readiness?.gemini_available)}
            label={readiness?.gemini_available ? "Gemini Available" : `Gemini (${readiness?.gemini_status || "Fallback"})`}
            advisory
          />
        </div>
      </div>

      {/* KPI Row */}
      <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-3">
        <KpiCard
          label="Infrastructure"
          value={
            services.length === 0
              ? "Waiting"
              : (stats?.unhealthy_services || 0) === 0
              ? "Healthy"
              : `${stats?.unhealthy_services} Degraded`
          }
          sub={`${stats?.healthy_services || 0}/${services.length || 3} services up`}
          icon={<Activity className="w-4 h-4 text-emerald-400" />}
          accent={(stats?.unhealthy_services || 0) > 0 ? "text-rose-300" : "text-emerald-300"}
        />
        <KpiCard
          label="Incidents"
          value={`${stats?.active_incidents ?? 0} Active`}
          sub={`${stats?.resolved ?? 0} resolved / ${stats?.incidents ?? 0} total`}
          icon={<Flame className="w-4 h-4 text-amber-400" />}
        />
        <KpiCard
          label="Mean Time to Recover"
          value={mttrText}
          sub="Verified resolution"
          icon={<Clock className="w-4 h-4 text-cyan-400" />}
        />
        <KpiCard
          label="Memory Hit Rate"
          value={`L1 ${l1Rate}`}
          sub={`L2 ${l2Rate} (${stats?.l1_hits || 0} L1 / ${stats?.l2_hits || 0} L2)`}
          icon={<Database className="w-4 h-4 text-teal-400" />}
        />
        <KpiCard
          label="LLM Invocations"
          value={`${stats?.llm_calls ?? 0}`}
          sub={`${stats?.llm_calls_avoided ?? 0} avoided via memory`}
          icon={<Brain className="w-4 h-4 text-purple-400" />}
        />
        <KpiCard
          label="Verified Recovery"
          value={successRateText}
          sub={`Policy: ${stats?.promotion_policy || "mvp"}`}
          icon={<ShieldCheck className="w-4 h-4 text-emerald-400" />}
        />
      </div>

      {/* Live Topology */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">
              Service Dependency Topology
            </h2>
            <p className="text-xs text-slate-400">
              Event-driven Docker listener + sub-second telemetry across Gateway → Orders → Inventory
            </p>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("infrastructure")}
            className="text-xs text-cyan-400 hover:text-cyan-300 font-medium"
          >
            Inspect Infrastructure →
          </button>
        </div>
        <TopologyView services={services} activeIncident={activeIncident} compact />
      </div>

      {/* Active Incident + Approval + Demo Fault Controls */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <div className="xl:col-span-2 rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-100">
              Active Investigation &amp; Recovery
            </h2>
            {selectedDetail?.incident && (
              <IncidentStateBadge state={selectedDetail.incident.state} />
            )}
          </div>

          {selectedDetail ? (
            <div className="space-y-3">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
                <div className="bg-[#060b14] rounded-lg p-3 border border-slate-800">
                  <div className="text-slate-500">Root Service</div>
                  <div className="font-semibold text-slate-100 mt-0.5 capitalize">
                    {selectedDetail.incident.root_service}
                  </div>
                </div>
                <div className="bg-[#060b14] rounded-lg p-3 border border-slate-800">
                  <div className="text-slate-500">Symptom</div>
                  <div className="font-mono text-amber-300 mt-0.5">
                    {selectedDetail.incident.symptom}
                  </div>
                </div>
                <div className="bg-[#060b14] rounded-lg p-3 border border-slate-800">
                  <div className="text-slate-500">Intelligence Source</div>
                  <div className="mt-1">
                    {selectedDetail.plan ? (
                      <SourceBadge source={selectedDetail.plan.source} />
                    ) : (
                      <span className="text-slate-400">Pending</span>
                    )}
                  </div>
                </div>
                <div className="bg-[#060b14] rounded-lg p-3 border border-slate-800">
                  <div className="text-slate-500">Diagnosis Time</div>
                  <div className="font-mono text-cyan-300 mt-0.5">
                    {selectedDetail.routing
                      ? `${selectedDetail.routing.inference_duration_ms.toFixed(1)}ms`
                      : "—"}
                  </div>
                </div>
              </div>

              {selectedDetail.routing && (
                <div className="text-xs bg-[#060b14] rounded-lg p-3 border border-slate-800/80 text-slate-300">
                  <span className="text-purple-300 font-medium">
                    {selectedDetail.routing.selected_model}:
                  </span>{" "}
                  {selectedDetail.routing.reason}
                </div>
              )}

              {selectedDetail.latency_breakdown && (
                <div className="bg-[#060b14] rounded-lg p-3.5 border border-slate-800 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                      <Clock className="w-3.5 h-3.5 text-cyan-400" />
                      Recovery Latency Breakdown
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-medium">
                      <span className="px-2 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 uppercase">
                        {selectedDetail.latency_breakdown.verification_profile} profile
                      </span>
                      <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                        {selectedDetail.latency_breakdown.trigger}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded border ${
                          selectedDetail.latency_breakdown.post_recovery_status === "relapsed"
                            ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
                            : selectedDetail.latency_breakdown.post_recovery_status === "sustained"
                            ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                            : "bg-amber-500/15 text-amber-300 border-amber-500/30"
                        }`}
                      >
                        Post-Recovery: {selectedDetail.latency_breakdown.post_recovery_status}
                      </span>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-xs">
                    <div className="rounded bg-[#0b1220] px-2.5 py-2 border border-slate-800/80">
                      <div className="text-[10px] text-slate-500">Detection</div>
                      <div className="font-mono text-slate-200 mt-0.5">
                        {selectedDetail.latency_breakdown.detection_ms.toFixed(0)}ms
                      </div>
                    </div>
                    <div className="rounded bg-[#0b1220] px-2.5 py-2 border border-slate-800/80">
                      <div className="text-[10px] text-slate-500">RCA / Route</div>
                      <div className="font-mono text-slate-200 mt-0.5">
                        {selectedDetail.latency_breakdown.rca_ms.toFixed(1)}ms
                      </div>
                    </div>
                    <div className="rounded bg-[#0b1220] px-2.5 py-2 border border-slate-800/80">
                      <div className="text-[10px] text-slate-500">Execution</div>
                      <div className="font-mono text-slate-200 mt-0.5">
                        {selectedDetail.latency_breakdown.execution_ms.toFixed(0)}ms
                      </div>
                    </div>
                    <div className="rounded bg-[#0b1220] px-2.5 py-2 border border-slate-800/80">
                      <div className="text-[10px] text-slate-500">Verification</div>
                      <div className="font-mono text-slate-200 mt-0.5">
                        {(selectedDetail.latency_breakdown.verification_ms / 1000).toFixed(2)}s
                      </div>
                    </div>
                    <div className="rounded bg-[#0b1220] px-2.5 py-2 border border-emerald-500/30">
                      <div className="text-[10px] text-slate-500">Total Recovery</div>
                      <div className="font-mono font-semibold text-emerald-300 mt-0.5">
                        {(selectedDetail.latency_breakdown.total_recovery_ms / 1000).toFixed(2)}s
                      </div>
                    </div>
                    <div className="rounded bg-[#0b1220] px-2.5 py-2 border border-slate-800/80">
                      <div className="text-[10px] text-slate-500">Intelligence</div>
                      <div className="font-mono text-purple-300 truncate mt-0.5" title={selectedDetail.latency_breakdown.intelligence_source}>
                        {selectedDetail.latency_breakdown.intelligence_source}
                      </div>
                    </div>
                    <div className="rounded bg-[#0b1220] px-2.5 py-2 border border-slate-800/80">
                      <div className="text-[10px] text-slate-500">LLM Avoided</div>
                      <div className="font-mono text-cyan-300 mt-0.5">
                        {selectedDetail.latency_breakdown.llm_calls_avoided} ({selectedDetail.latency_breakdown.llm_calls} used)
                      </div>
                    </div>
                  </div>
                </div>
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
                  className="text-xs text-cyan-400 hover:text-cyan-300 font-medium"
                >
                  Open Full Incident Evidence &amp; Timeline →
                </button>
              </div>
            </div>
          ) : (
            <div className="rounded-lg bg-[#060b14] border border-slate-800 p-6 text-center text-xs text-slate-400">
              <CheckCircle2 className="w-6 h-6 text-emerald-400 mx-auto mb-2" />
              No incidents recorded yet. System is actively monitoring live traffic.
            </div>
          )}
        </div>

        {/* Controlled Fault Injection Panel */}
        <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
              <Zap className="w-4 h-4 text-amber-400" />
              Demo Fault Controls
            </h2>
            <span
              className={`inline-flex items-center gap-1 text-[10px] font-semibold px-2 py-0.5 rounded border ${
                authStatus === "authorized"
                  ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                  : "bg-amber-500/15 text-amber-300 border-amber-500/30"
              }`}
            >
              {authStatus === "authorized" ? (
                <>
                  <Unlock className="w-3 h-3" /> Authorized
                </>
              ) : (
                <>
                  <Lock className="w-3 h-3" /> Unauthorized
                </>
              )}
            </span>
          </div>

          {/* Operator Token Validation Bar */}
          <div className="rounded-lg bg-[#060b14] border border-slate-800 p-2.5 space-y-1.5">
            <div className="flex items-center justify-between text-[11px] text-slate-400">
              <span>Operator Token (.env APPROVAL_TOKEN)</span>
              {authStatus === "authorized" && (
                <button
                  type="button"
                  onClick={() => void handleClearToken()}
                  className="text-rose-300 hover:text-rose-200 underline"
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
                    ? "Authorized token saved (paste to replace)"
                    : "Paste APPROVAL_TOKEN..."
                }
                className="flex-1 min-w-0 rounded bg-[#0b1220] border border-slate-700 px-2 py-1 text-[11px] text-slate-100 focus:outline-none focus:border-cyan-500"
              />
              <button
                type="button"
                disabled={authBusy}
                onClick={() => void handleSaveToken()}
                className="px-2.5 py-1 rounded bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-[11px] font-semibold text-white shrink-0"
              >
                {authBusy ? "Checking..." : "Save"}
              </button>
            </div>
            <p className="text-[10px] text-slate-500 leading-snug">
              Stored in local browser storage per origin for local demo controls; validated via <code className="text-slate-400">/api/auth/verify</code>.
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
                  title="Scenario 1 — Live Container Outage"
                  subtitle="Stop Inventory via Docker adapter · Event-driven deterministic restart"
                  disabled={disabledBase || invCooldown > 0 || !readiness?.containers?.inventory}
                  cooldownSec={invCooldown}
                  active={activeScenario?.key === "s1_outage"}
                  onClick={() => void triggerScenario("s1_outage", "inventory", "outage")}
                />
                <ScenarioButton
                  title="Scenario 2 — Repeated Orders Socket Failure"
                  subtitle={
                    readiness?.l1_socket_failure_ready && l1Action?.type
                      ? `Cached: ${l1Action.type}(${l1Action.service}) · ${(readiness.l1_cached_root_cause || "").slice(0, 48)}`
                      : "Reproducible Orders socket_failure · Builds & reuses L1/L2 cache"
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
                  title="Scenario 3 — Unfamiliar Infrastructure Failure"
                  subtitle="Inject novel fault · RF abstention -> Gemini Flash + Adaption"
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
                  className="w-full flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-cyan-600/20 hover:bg-cyan-600/30 disabled:opacity-50 border border-cyan-500/40 text-cyan-200 transition-colors"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  Reset All Demo Services
                </button>
              </div>
            );
          })()}

          {activeScenario && (
            <div className="rounded-lg bg-[#060b14] border border-cyan-500/30 p-3 space-y-2 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-cyan-300">
                  Live Scenario Telemetry
                </span>
                <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-200 font-semibold text-[11px]">
                  {activeScenario.status}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-1.5 text-[11px]">
                <div>
                  <span className="text-slate-500">Elapsed Timer:</span>{" "}
                  <span className="font-mono text-emerald-300">
                    {(
                      (activeScenario.finalDurationMs !== null
                        ? activeScenario.finalDurationMs
                        : Math.max(0, nowMs - activeScenario.injectedAtMs)) / 1000
                    ).toFixed(1)}
                    s
                  </span>
                </div>
                <div>
                  <span className="text-slate-500">Incident:</span>{" "}
                  <span className="font-mono text-slate-200">
                    {activeScenario.incidentId ? `#${activeScenario.incidentId.slice(0, 8)}` : "Pending"}
                  </span>
                </div>
                <div className="col-span-2 truncate">
                  <span className="text-slate-500">Source:</span>{" "}
                  <span className="font-mono text-purple-300">
                    {scenarioDetail?.routing?.selected_model || "Pending"}
                  </span>
                </div>
                <div>
                  <span className="text-slate-500">Action:</span>{" "}
                  <span className="font-mono text-slate-200">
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
                  <span className="text-slate-500">Probes:</span>{" "}
                  <span className="font-mono text-slate-200">
                    {(() => {
                      const samples = scenarioDetail?.attempts?.[0]?.verification?.samples;
                      if (!samples) return "0/6";
                      const passed = samples.filter((s) => s.ok).length;
                      return `${passed}/${samples.length}`;
                    })()}
                  </span>
                </div>
                <div>
                  <span className="text-slate-500">LLM Calls:</span>{" "}
                  <span className="font-mono text-slate-200">
                    {scenarioDetail?.routing?.llm_used ? 1 : 0}
                  </span>
                </div>
                <div>
                  <span className="text-slate-500">Controller Total:</span>{" "}
                  <span className="font-mono text-cyan-300">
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
                  ? "bg-rose-500/10 border-rose-500/30 text-rose-200"
                  : "bg-[#060b14] border-slate-800 text-slate-300"
              }`}
            >
              {faultMsg}
            </div>
          )}
        </div>
      </div>

      {/* Live Event Stream */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <h2 className="text-sm font-semibold text-slate-100">
            Recent Controller Audit Events
          </h2>
          <div className="flex items-center gap-1.5 text-[11px]">
            <button
              type="button"
              onClick={() => setEventFilter("all")}
              className={`px-2 py-1 rounded border ${
                eventFilter === "all"
                  ? "bg-cyan-500/15 text-cyan-300 border-cyan-500/40"
                  : "bg-[#060b14] text-slate-400 border-slate-800 hover:text-slate-200"
              }`}
            >
              All Recent ({events.length})
            </button>
            {selectedDetail?.incident && (
              <button
                type="button"
                onClick={() => setEventFilter("selected")}
                className={`px-2 py-1 rounded border font-mono ${
                  eventFilter === "selected"
                    ? "bg-cyan-500/15 text-cyan-300 border-cyan-500/40"
                    : "bg-[#060b14] text-slate-400 border-slate-800 hover:text-slate-200"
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
            return (
              <div className="text-xs text-slate-500">
                No audit events recorded for this filter yet.
              </div>
            );
          }
          return (
            <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
              {filtered.slice(0, 25).map((ev) => {
                const summary = formatEventDetail(ev);
                const localTime = new Date(ev.timestamp).toLocaleTimeString();
                return (
                  <div
                    key={ev.seq}
                    title={JSON.stringify(ev.detail, null, 2)}
                    className="flex items-center justify-between gap-3 text-xs bg-[#060b14] rounded-lg px-3 py-2 border border-slate-800/70"
                  >
                    <div className="flex items-center gap-2 flex-1 min-w-0">
                      <span className="font-mono text-slate-500 shrink-0">#{ev.seq}</span>
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 text-cyan-300 font-mono text-[11px] shrink-0">
                        {ev.type}
                      </span>
                      {ev.incident_id && (
                        <span className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-400 font-mono text-[10px] shrink-0">
                          {ev.incident_id.slice(0, 8)}
                        </span>
                      )}
                      <span className="text-slate-300 truncate">{summary}</span>
                    </div>
                    <span className="font-mono text-[11px] text-slate-500 shrink-0">
                      {localTime}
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

function KpiCard({
  label,
  value,
  sub,
  icon,
  accent = "text-slate-100",
}: {
  label: string;
  value: string;
  sub: string;
  icon: React.ReactNode;
  accent?: string;
}) {
  return (
    <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-4">
      <div className="flex items-center justify-between text-xs text-slate-400">
        <span>{label}</span>
        {icon}
      </div>
      <div className={`text-lg font-bold mt-1.5 ${accent}`}>{value}</div>
      <div className="text-[11px] text-slate-500 mt-0.5 truncate">{sub}</div>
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
    ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
    : advisory
    ? "bg-slate-800/80 text-slate-300 border-slate-700"
    : "bg-amber-500/10 text-amber-300 border-amber-500/30";
  return <span className={`px-2 py-0.5 rounded border font-medium ${cls}`}>{label}</span>;
}

function ScenarioButton({
  title,
  subtitle,
  disabled,
  cooldownSec,
  active,
  onClick,
}: {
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
      className={`w-full text-left px-3 py-2 rounded-lg border transition-colors ${
        active
          ? "bg-cyan-500/15 border-cyan-500/50 text-cyan-100"
          : "bg-slate-900 hover:bg-slate-800 border-slate-700 text-slate-200 disabled:opacity-50 disabled:hover:bg-slate-900"
      }`}
    >
      <div className="flex items-center justify-between gap-2 text-xs font-medium">
        <span>{title}</span>
        {cooldownSec > 0 && (
          <span className="text-[10px] font-mono text-amber-300">Cooldown {cooldownSec.toFixed(0)}s</span>
        )}
      </div>
      <div className="text-[10px] text-slate-400 truncate mt-0.5">{subtitle}</div>
    </button>
  );
}
