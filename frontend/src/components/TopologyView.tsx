import React from "react";
import { ArrowRight, Cpu, HardDrive, Server } from "lucide-react";
import type { Incident, ServiceId, Telemetry } from "../types/api";
import { HealthBadge } from "./StatusBadge";

interface Props {
  services: Telemetry[];
  activeIncident?: Incident | null;
  compact?: boolean;
}

const ORDER: ServiceId[] = ["gateway", "orders", "inventory"];

export function TopologyView({ services, activeIncident, compact = false }: Props) {
  const byId = Object.fromEntries(services.map((s) => [s.service, s])) as Record<
    string,
    Telemetry | undefined
  >;

  const affected = new Set(activeIncident?.affected_services || []);
  const root = activeIncident?.root_service;

  return (
    <div className="flex flex-col lg:flex-row items-stretch lg:items-center gap-3">
      {ORDER.map((svcId, idx) => {
        const s = byId[svcId];
        const isRoot = root === svcId;
        const isAffected = affected.has(svcId);
        const isDown =
          s?.current_health_status
            ? s.current_health_status !== "healthy"
            : s?.health === "down" || (s?.error_rate !== null && (s?.error_rate ?? 0) > 0.1);
        const recentErr =
          s?.recent_requests && s.recent_requests > 0 && s.recent_error_rate !== undefined
            ? s.recent_error_rate
            : s?.error_rate;
        const activeSigs =
          s?.recent_requests && s.recent_requests > 0
            ? s.recent_log_signatures || []
            : s?.log_signatures || [];
        const residualSigs = (s?.log_signatures || []).filter((sig) => !activeSigs.includes(sig));

        const borderClass = isRoot
          ? "border-rose-500/60 shadow-[0_0_20px_rgba(244,63,94,0.12)]"
          : isAffected || isDown
          ? "border-amber-500/50"
          : "border-slate-800 hover:border-cyan-500/40";

        return (
          <React.Fragment key={svcId}>
            <div
              className={`flex-1 rounded-xl bg-[#0b1220] border ${borderClass} p-4 transition-colors`}
            >
              <div className="flex items-center justify-between gap-2 mb-3">
                <div className="flex items-center gap-2">
                  <div className="p-2 rounded-lg bg-slate-900 border border-slate-800 text-cyan-400">
                    <Server className="w-4 h-4" />
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-slate-100 capitalize">{svcId}</span>
                      <span className="text-[11px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 font-mono">
                        {s?.version || "—"}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-500 font-mono">
                      rev: {s?.config_revision || "—"}
                    </div>
                  </div>
                </div>
                {s ? <HealthBadge health={s.health} /> : <HealthBadge health="unknown" />}
              </div>

              <div className="grid grid-cols-3 gap-2 text-xs">
                <div className="rounded-lg bg-[#060b14] p-2 border border-slate-800/70">
                  <div className="text-slate-500">RPS</div>
                  <div className="font-mono text-slate-200 mt-0.5">
                    {s?.rps !== null && s?.rps !== undefined ? s.rps.toFixed(2) : "—"}
                  </div>
                </div>
                <div className="rounded-lg bg-[#060b14] p-2 border border-slate-800/70">
                  <div className="text-slate-500">p95</div>
                  <div
                    className={`font-mono mt-0.5 ${
                      (s?.p95_ms ?? 0) > 400 ? "text-amber-300" : "text-slate-200"
                    }`}
                  >
                    {s?.p95_ms !== null && s?.p95_ms !== undefined ? `${s.p95_ms.toFixed(0)}ms` : "—"}
                  </div>
                </div>
                <div className="rounded-lg bg-[#060b14] p-2 border border-slate-800/70">
                  <div className="text-slate-500">Errors (6s / 30s)</div>
                  <div
                    className={`font-mono mt-0.5 ${
                      (recentErr ?? 0) > 0.1 ? "text-rose-300" : "text-slate-200"
                    }`}
                  >
                    {recentErr !== null && recentErr !== undefined
                      ? `${(recentErr * 100).toFixed(1)}%`
                      : "—"}
                    <span className="text-[10px] text-slate-500 ml-1">
                      / {s?.error_rate !== null && s?.error_rate !== undefined ? `${(s.error_rate * 100).toFixed(0)}%` : "—"}
                    </span>
                  </div>
                </div>
              </div>

              {!compact && (
                <div className="mt-3 pt-3 border-t border-slate-800/70 flex items-center justify-between text-xs text-slate-400">
                  <span className="inline-flex items-center gap-1">
                    <Cpu className="w-3.5 h-3.5 text-slate-500" />
                    CPU:{" "}
                    <span className="font-mono text-slate-200">
                      {s?.cpu_pct !== null && s?.cpu_pct !== undefined ? `${s.cpu_pct.toFixed(1)}%` : "—"}
                    </span>
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <HardDrive className="w-3.5 h-3.5 text-slate-500" />
                    Mem:{" "}
                    <span className="font-mono text-slate-200">
                      {s?.memory_mb !== null && s?.memory_mb !== undefined
                        ? `${s.memory_mb.toFixed(1)} MB`
                        : "—"}
                    </span>
                  </span>
                </div>
              )}

              {(activeSigs.length > 0 || residualSigs.length > 0) && (
                <div className="mt-2 flex flex-wrap gap-1">
                  {activeSigs.map((sig) => (
                    <span
                      key={sig}
                      className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-rose-500/10 text-rose-300 border border-rose-500/20"
                    >
                      {sig}
                    </span>
                  ))}
                  {residualSigs.map((sig) => (
                    <span
                      key={`res-${sig}`}
                      title="Historical signature from earlier in the 30s window; fresh traffic is healthy"
                      className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-slate-800/80 text-slate-400 border border-slate-700"
                    >
                      {sig} (residual)
                    </span>
                  ))}
                </div>
              )}

              {isRoot && (
                <div className="mt-2 text-[11px] font-medium text-rose-300">
                  Root Cause Service
                </div>
              )}
            </div>

            {idx < ORDER.length - 1 && (
              <div className="hidden lg:flex items-center justify-center text-slate-600">
                <ArrowRight
                  className={`w-5 h-5 ${
                    affected.has(ORDER[idx]) && affected.has(ORDER[idx + 1])
                      ? "text-rose-400"
                      : "text-cyan-500/50"
                  }`}
                />
              </div>
            )}
          </React.Fragment>
        );
      })}
    </div>
  );
}
