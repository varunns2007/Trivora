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
import { api } from "../services/api";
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
      setFaultMsg(err instanceof Error ? err.message : "Fault action failed");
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
              Live 2-second telemetry across Gateway → Orders → Inventory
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
            Trigger controlled demo scenarios (requires Operator Token in Settings).
          </p>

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
        <h2 className="text-sm font-semibold text-slate-100 mb-3">
          Recent Controller Audit Events
        </h2>
        {events.length === 0 ? (
          <div className="text-xs text-slate-500">No events recorded yet.</div>
        ) : (
          <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
            {events.slice(0, 15).map((ev) => (
              <div
                key={ev.seq}
                className="flex items-start justify-between gap-3 text-xs bg-[#060b14] rounded-lg px-3 py-2 border border-slate-800/70"
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span className="font-mono text-slate-500">#{ev.seq}</span>
                  <span className="px-1.5 py-0.5 rounded bg-slate-800 text-cyan-300 font-mono text-[11px]">
                    {ev.type}
                  </span>
                  <span className="text-slate-300 truncate">
                    {JSON.stringify(ev.detail)}
                  </span>
                </div>
                <span className="font-mono text-[11px] text-slate-500 shrink-0">
                  {ev.timestamp.slice(11, 19)}Z
                </span>
              </div>
            ))}
          </div>
        )}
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
