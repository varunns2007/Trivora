import React from "react";
import type { Incident, Telemetry } from "../types/api";
import { TopologyView } from "../components/TopologyView";
import { HealthBadge } from "../components/StatusBadge";

interface Props {
  services: Telemetry[];
  incidents: Incident[];
}

export function InfrastructurePage({ services, incidents }: Props) {
  const activeIncident =
    incidents.find((i) => i.state !== "RESOLVED" && i.state !== "ESCALATED") || null;

  return (
    <div className="space-y-6">
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
        <h2 className="text-sm font-semibold text-slate-100 mb-1">
          Live Microservice Dependency Topology
        </h2>
        <p className="text-xs text-slate-400 mb-4">
          Real-time service mesh state, versions, rolling 30-second window metrics, and failure paths.
        </p>
        <TopologyView services={services} activeIncident={activeIncident} />
      </div>

      <div className="rounded-xl bg-[#0b1220] border border-slate-800 overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-800">
          <h3 className="text-sm font-semibold text-slate-100">
            Normalized Service Telemetry (Contract A)
          </h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="bg-[#060b14] text-slate-400 uppercase tracking-wider text-[11px]">
              <tr>
                <th className="px-4 py-3">Service</th>
                <th className="px-4 py-3">Health</th>
                <th className="px-4 py-3">Version</th>
                <th className="px-4 py-3">Config</th>
                <th className="px-4 py-3">Requests (30s)</th>
                <th className="px-4 py-3">RPS</th>
                <th className="px-4 py-3">p95 Latency</th>
                <th className="px-4 py-3">Error Rate</th>
                <th className="px-4 py-3">CPU / Mem</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {services.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-6 text-center text-slate-500">
                    Waiting for first 2-second telemetry poll...
                  </td>
                </tr>
              ) : (
                services.map((s) => (
                  <tr key={s.service} className="hover:bg-slate-900/40">
                    <td className="px-4 py-3 font-semibold capitalize text-slate-100">
                      {s.service}
                    </td>
                    <td className="px-4 py-3">
                      <HealthBadge health={s.health} />
                    </td>
                    <td className="px-4 py-3 font-mono text-cyan-300">{s.version}</td>
                    <td className="px-4 py-3 font-mono text-slate-400">{s.config_revision}</td>
                    <td className="px-4 py-3 font-mono text-slate-200">{s.requests}</td>
                    <td className="px-4 py-3 font-mono text-slate-200">
                      {s.rps !== null ? s.rps.toFixed(2) : "—"}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-200">
                      {s.p95_ms !== null ? `${s.p95_ms.toFixed(1)} ms` : "—"}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-200">
                      {s.error_rate !== null ? `${(s.error_rate * 100).toFixed(1)}%` : "—"}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-400">
                      {s.cpu_pct !== null ? `${s.cpu_pct.toFixed(1)}%` : "—"} /{" "}
                      {s.memory_mb !== null ? `${s.memory_mb.toFixed(1)} MB` : "—"}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
