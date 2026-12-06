import React, { useState } from "react";
import {
  Activity,
  Brain,
  CheckCircle2,
  Clock,
  Database,
  Flame,
  RotateCcw,
  ShieldCheck,
  Zap,
} from "lucide-react";
import { api, getStoredToken, setStoredToken } from "../services/api";
import type {
  EventRecord,
  Incident,
  IncidentDetailResponse,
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
  return typeof d.message === "string" ? d.message : JSON.stringify(d);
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
  const [tokenInput, setTokenInput] = useState(() => getStoredToken());
  const [hasToken, setHasToken] = useState(() => Boolean(getStoredToken()));
  const [eventFilter, setEventFilter] = useState<"all" | "selected">("all");

  const activeIncident =
    incidents.find((i) => i.state !== "RESOLVED" && i.state !== "ESCALATED") || null;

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

  const triggerFault = async (service: ServiceId, mode: string) => {
    setFaultBusy(true);
    setFaultMsg(null);
    try {
      const res = await api.injectFault(service, mode);
      setFaultMsg(res.detail);
      onRefresh();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Fault action failed";
      setFaultMsg(
        msg.toLowerCase().includes("token") || msg.includes("403")
          ? `${msg} — Enter APPROVAL_TOKEN above (or in Settings) to trigger demo faults.`
          : msg
      );
      setHasToken(Boolean(getStoredToken()));
    } finally {
      setFaultBusy(false);
    }
  };

  return (
    <div className="space-y-6">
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
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
              <Zap className="w-4 h-4 text-amber-400" />
              Demo Fault Controls
            </h2>
            <span className="text-[10px] uppercase tracking-wider text-slate-500">
              Owned Services
            </span>
          </div>
          <p className="text-xs text-slate-400">
            Trigger controlled demo scenarios. Ambiguous/Latency/v2 faults build and hit L1/L2 cache; Outage runs deterministic recovery (unknown traffic blocks blind cache).
          </p>

          {!hasToken && (
            <div className="rounded-lg bg-amber-500/10 border border-amber-500/30 p-2.5 space-y-2">
              <div className="text-[11px] text-amber-200 font-medium">
                Operator Token required to inject demo faults or approve rollbacks:
              </div>
              <div className="flex gap-1.5">
                <input
                  type="password"
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                  placeholder="Paste APPROVAL_TOKEN..."
                  className="flex-1 min-w-0 rounded bg-[#060b14] border border-slate-700 px-2 py-1 text-[11px] text-slate-100 focus:outline-none focus:border-cyan-500"
                />
                <button
                  type="button"
                  onClick={() => {
                    setStoredToken(tokenInput);
                    setHasToken(Boolean(getStoredToken()));
                    setFaultMsg(getStoredToken() ? "Operator token saved." : "Token cleared.");
                  }}
                  className="px-2.5 py-1 rounded bg-cyan-600 hover:bg-cyan-500 text-[11px] font-semibold text-white shrink-0"
                >
                  Save
                </button>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 gap-2">
            <button
              type="button"
              disabled={faultBusy}
              onClick={() => void triggerFault("inventory", "outage")}
              className="w-full text-left px-3 py-2 rounded-lg text-xs font-medium bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 transition-colors"
            >
              Scenario 1: Stop Inventory (Outage)
            </button>
            <button
              type="button"
              disabled={faultBusy}
              onClick={() => void triggerFault("orders", "ambiguous_fault")}
              className="w-full text-left px-3 py-2 rounded-lg text-xs font-medium bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 transition-colors"
            >
              Scenario 2/3: Inject Ambiguous Orders Fault
            </button>
            <button
              type="button"
              disabled={faultBusy}
              onClick={() => void triggerFault("orders", "latency_spike")}
              className="w-full text-left px-3 py-2 rounded-lg text-xs font-medium bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 transition-colors"
            >
              Inject Orders Latency Spike
            </button>
            <button
              type="button"
              disabled={faultBusy}
              onClick={() => void triggerFault("orders", "bad_deploy_v2")}
              className="w-full text-left px-3 py-2 rounded-lg text-xs font-medium bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 transition-colors"
            >
              Scenario 5: Deploy Faulty Orders v2
            </button>
            <button
              type="button"
              disabled={faultBusy}
              onClick={async () => {
                await triggerFault("inventory", "clear");
                await triggerFault("orders", "clear");
                await triggerFault("gateway", "clear");
              }}
              className="w-full flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-cyan-600/20 hover:bg-cyan-600/30 border border-cyan-500/40 text-cyan-200 transition-colors"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              Reset All Demo Services
            </button>
          </div>

          {faultMsg && (
            <div className="text-xs rounded-lg bg-[#060b14] border border-slate-800 p-2.5 text-slate-300">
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
