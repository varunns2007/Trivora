import React, { useMemo, useState } from "react";
import { Activity, Cpu, HardDrive, Network } from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type {
  Incident,
  IncidentDetailResponse,
  ServiceId,
  Telemetry,
  TelemetryHistoryPoint,
} from "../types/api";
import { TopologyView } from "../components/TopologyView";
import { HealthBadge } from "../components/StatusBadge";

interface Props {
  services: Telemetry[];
  telemetryHistory: Record<ServiceId, TelemetryHistoryPoint[]>;
  incidents: Incident[];
  selectedDetail?: IncidentDetailResponse | null;
}

const SVC_COLORS: Record<ServiceId, string> = {
  gateway: "#00D9FF",
  orders: "#A78BFA",
  inventory: "#00E59B",
};

const TOOLTIP_STYLE = {
  backgroundColor: "#090909",
  borderColor: "#262626",
  borderRadius: "8px",
  fontSize: "11px",
  color: "#F5F5F5",
};

export function InfrastructurePage({
  services,
  telemetryHistory,
  incidents,
  selectedDetail,
}: Props) {
  const [sampleLimit, setSampleLimit] = useState<number>(60);
  const [errFocusService, setErrFocusService] = useState<ServiceId>("gateway");

  const activeIncident =
    incidents.find((i) => i.state !== "RESOLVED" && i.state !== "ESCALATED") || null;

  const mergedSeries = useMemo(() => {
    const gw = telemetryHistory.gateway.slice(-sampleLimit);
    const ord = telemetryHistory.orders.slice(-sampleLimit);
    const inv = telemetryHistory.inventory.slice(-sampleLimit);
    const len = Math.max(gw.length, ord.length, inv.length);
    const rows: Array<Record<string, string | number>> = [];
    for (let i = 0; i < len; i++) {
      const g = gw[i];
      const o = ord[i];
      const n = inv[i];
      const label = g?.label || o?.label || n?.label || `${i}`;
      rows.push({
        label,
        gateway_cpu: g?.cpu_pct ?? 0,
        orders_cpu: o?.cpu_pct ?? 0,
        inventory_cpu: n?.cpu_pct ?? 0,
        gateway_mem: g?.memory_mb ?? 0,
        orders_mem: o?.memory_mb ?? 0,
        inventory_mem: n?.memory_mb ?? 0,
        gateway_rps: g?.rps ?? 0,
        orders_rps: o?.rps ?? 0,
        inventory_rps: n?.rps ?? 0,
        gateway_p95: g?.p95_ms ?? 0,
        orders_p95: o?.p95_ms ?? 0,
        inventory_p95: n?.p95_ms ?? 0,
      });
    }
    return rows;
  }, [telemetryHistory, sampleLimit]);

  const errorFocusSeries = useMemo(
    () =>
      telemetryHistory[errFocusService].slice(-sampleLimit).map((pt) => ({
        label: pt.label,
        recent_err: pt.recent_error_rate_pct,
        historical_err: pt.error_rate_pct,
      })),
    [telemetryHistory, errFocusService, sampleLimit]
  );

  const hasCharts = mergedSeries.length >= 2;

  return (
    <div className="space-y-5">
      {/* Interactive Topology */}
      <div className="sl-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
              <Network className="w-4 h-4 text-[#00D9FF]" />
              Live Microservice Dependency Mesh
            </h2>
            <p className="text-xs text-[#858585]">
              Service versions, recent (6s) vs historical (30s) rolling windows, and live causal propagation.
            </p>
          </div>
          <div className="flex items-center gap-1 text-[11px] font-mono">
            {[
              { n: 15, label: "Last 15s" },
              { n: 30, label: "Last 30s" },
              { n: 60, label: "All Buffered" },
            ].map((opt) => (
              <button
                key={opt.n}
                type="button"
                onClick={() => setSampleLimit(opt.n)}
                className={`px-2.5 py-1 rounded border transition-colors ${
                  sampleLimit === opt.n
                    ? "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/40"
                    : "bg-[#050505] text-[#858585] border-[#202020] hover:text-[#F5F5F5]"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        <TopologyView
          services={services}
          activeIncident={activeIncident}
          selectedDetail={selectedDetail}
        />
      </div>

      {/* Availability Heatmap */}
      <div className="sl-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
            <Activity className="w-4 h-4 text-[#00E59B]" />
            Service Health Timeline &amp; Availability Heatmap
          </h3>
          <div className="flex items-center gap-3 text-[10px] font-mono text-[#858585]">
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm bg-[#00E59B]" /> Healthy
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm bg-[#FFB020]" /> Degraded
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm bg-[#FF4057]" /> Down
            </span>
          </div>
        </div>

        <div className="space-y-2.5">
          {(["gateway", "orders", "inventory"] as ServiceId[]).map((svc) => {
            const pts = telemetryHistory[svc].slice(-sampleLimit);
            const cur = services.find((s) => s.service === svc);
            return (
              <div key={svc} className="sl-surface-well p-3 flex flex-col sm:flex-row sm:items-center gap-3">
                <div className="w-40 shrink-0 flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold capitalize text-[#F5F5F5]">{svc}</span>
                  <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-[#101010] border border-[#202020] text-[#00D9FF]">
                    {cur?.version || "—"}
                  </span>
                </div>
                {pts.length === 0 ? (
                  <div className="text-[11px] font-mono text-[#858585]">
                    Awaiting first live sample...
                  </div>
                ) : (
                  <div className="flex-1 flex items-center gap-1 overflow-hidden">
                    {pts.map((p, idx) => (
                      <div
                        key={`${svc}-${idx}`}
                        title={`${p.label}Z · status=${p.current_health_status} · recentErr=${p.recent_error_rate_pct}% · p95=${p.recent_p95_ms}ms`}
                        className={`h-5 flex-1 min-w-[4px] max-w-[14px] rounded-[2px] ${
                          p.current_health_status === "down"
                            ? "bg-[#FF4057]"
                            : p.current_health_status === "degraded"
                            ? "bg-[#FFB020]"
                            : "bg-[#00E59B]/85"
                        }`}
                      />
                    ))}
                  </div>
                )}
                <div className="text-[11px] font-mono text-[#858585] shrink-0">
                  {pts.length} samples
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Resource & Traffic Time-Series */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <ChartCard
          title="CPU Utilization (%)"
          subtitle="Non-blocking Docker engine stats cache"
          icon={<Cpu className="w-4 h-4 text-[#00D9FF]" />}
          empty={!hasCharts}
        >
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={mergedSeries}>
              <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
              <XAxis dataKey="label" stroke="#858585" fontSize={10} />
              <YAxis stroke="#858585" fontSize={10} unit="%" />
              <Tooltip contentStyle={TOOLTIP_STYLE} />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              <Area type="monotone" dataKey="gateway_cpu" name="gateway" stroke={SVC_COLORS.gateway} fill={SVC_COLORS.gateway} fillOpacity={0.12} isAnimationActive={false} />
              <Area type="monotone" dataKey="orders_cpu" name="orders" stroke={SVC_COLORS.orders} fill={SVC_COLORS.orders} fillOpacity={0.12} isAnimationActive={false} />
              <Area type="monotone" dataKey="inventory_cpu" name="inventory" stroke={SVC_COLORS.inventory} fill={SVC_COLORS.inventory} fillOpacity={0.12} isAnimationActive={false} />
            </AreaChart>
          </ResponsiveContainer>
        </ChartCard>

        <ChartCard
          title="Memory Consumption (MB)"
          subtitle="Container RSS usage over live polling buffer"
          icon={<HardDrive className="w-4 h-4 text-[#A78BFA]" />}
          empty={!hasCharts}
        >
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={mergedSeries}>
              <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
              <XAxis dataKey="label" stroke="#858585" fontSize={10} />
              <YAxis stroke="#858585" fontSize={10} unit=" MB" />
              <Tooltip contentStyle={TOOLTIP_STYLE} />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              <Area type="monotone" dataKey="gateway_mem" name="gateway" stroke={SVC_COLORS.gateway} fill={SVC_COLORS.gateway} fillOpacity={0.1} isAnimationActive={false} />
              <Area type="monotone" dataKey="orders_mem" name="orders" stroke={SVC_COLORS.orders} fill={SVC_COLORS.orders} fillOpacity={0.1} isAnimationActive={false} />
              <Area type="monotone" dataKey="inventory_mem" name="inventory" stroke={SVC_COLORS.inventory} fill={SVC_COLORS.inventory} fillOpacity={0.1} isAnimationActive={false} />
            </AreaChart>
          </ResponsiveContainer>
        </ChartCard>

        <ChartCard
          title="Request Throughput (RPS)"
          subtitle="Live 30s normalized request rate"
          icon={<Activity className="w-4 h-4 text-[#00E59B]" />}
          empty={!hasCharts}
        >
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={mergedSeries}>
              <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
              <XAxis dataKey="label" stroke="#858585" fontSize={10} />
              <YAxis stroke="#858585" fontSize={10} />
              <Tooltip contentStyle={TOOLTIP_STYLE} />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              <Line type="monotone" dataKey="gateway_rps" name="gateway" stroke={SVC_COLORS.gateway} dot={false} strokeWidth={1.8} isAnimationActive={false} />
              <Line type="monotone" dataKey="orders_rps" name="orders" stroke={SVC_COLORS.orders} dot={false} strokeWidth={1.8} isAnimationActive={false} />
              <Line type="monotone" dataKey="inventory_rps" name="inventory" stroke={SVC_COLORS.inventory} dot={false} strokeWidth={1.8} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </ChartCard>

        <ChartCard
          title="p95 Latency (ms)"
          subtitle="Per-service tail latency across requests"
          icon={<Activity className="w-4 h-4 text-[#FFB020]" />}
          empty={!hasCharts}
        >
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={mergedSeries}>
              <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
              <XAxis dataKey="label" stroke="#858585" fontSize={10} />
              <YAxis stroke="#858585" fontSize={10} unit="ms" />
              <Tooltip contentStyle={TOOLTIP_STYLE} />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              <Line type="monotone" dataKey="gateway_p95" name="gateway" stroke={SVC_COLORS.gateway} dot={false} strokeWidth={1.8} isAnimationActive={false} />
              <Line type="monotone" dataKey="orders_p95" name="orders" stroke={SVC_COLORS.orders} dot={false} strokeWidth={1.8} isAnimationActive={false} />
              <Line type="monotone" dataKey="inventory_p95" name="inventory" stroke={SVC_COLORS.inventory} dot={false} strokeWidth={1.8} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </ChartCard>
      </div>

      {/* Recent (6s) vs Historical (30s) Error Rate */}
      <div className="sl-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-[#F5F5F5]">
              Recent (6s) vs. Historical (30s) Error Rate Separation
            </h3>
            <p className="text-xs text-[#858585]">
              Distinguishes active live failures from draining 30-second historical rolling statistics.
            </p>
          </div>
          <div className="flex items-center gap-1 text-[11px] font-mono">
            {(["gateway", "orders", "inventory"] as ServiceId[]).map((svc) => (
              <button
                key={svc}
                type="button"
                onClick={() => setErrFocusService(svc)}
                className={`px-2.5 py-1 rounded border capitalize ${
                  errFocusService === svc
                    ? "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/40"
                    : "bg-[#050505] text-[#858585] border-[#202020] hover:text-[#F5F5F5]"
                }`}
              >
                {svc}
              </button>
            ))}
          </div>
        </div>
        <div className="h-56">
          {errorFocusSeries.length < 2 ? (
            <div className="h-full sl-surface-well flex items-center justify-center text-xs font-mono text-[#858585]">
              Collecting live samples for {errFocusService}...
            </div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={errorFocusSeries}>
                <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
                <XAxis dataKey="label" stroke="#858585" fontSize={10} />
                <YAxis stroke="#858585" fontSize={10} unit="%" domain={[0, 100]} />
                <Tooltip contentStyle={TOOLTIP_STYLE} />
                <Legend wrapperStyle={{ fontSize: "11px" }} />
                <Area
                  type="monotone"
                  dataKey="historical_err"
                  name="30s Historical Error %"
                  stroke="#FFB020"
                  fill="#FFB020"
                  fillOpacity={0.1}
                  isAnimationActive={false}
                />
                <Area
                  type="monotone"
                  dataKey="recent_err"
                  name="6s Recent Error %"
                  stroke="#FF4057"
                  fill="#FF4057"
                  fillOpacity={0.18}
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>

      {/* Contract A Telemetry Table */}
      <div className="sl-card overflow-hidden">
        <div className="px-5 py-3.5 border-b border-[#202020] flex items-center justify-between">
          <h3 className="text-sm font-semibold text-[#F5F5F5]">
            Normalized Service Telemetry (Contract A)
          </h3>
          <span className="text-[11px] font-mono text-[#858585]">
            Recent 6s window + Historical 30s window
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="bg-[#050505] text-[#858585] uppercase tracking-wider text-[10px] font-mono">
              <tr>
                <th className="px-4 py-3">Service</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Version / Rev</th>
                <th className="px-4 py-3">Depends On</th>
                <th className="px-4 py-3">Req (6s / 30s)</th>
                <th className="px-4 py-3">p95 (6s / 30s)</th>
                <th className="px-4 py-3">Err (6s / 30s)</th>
                <th className="px-4 py-3">CPU / Mem</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a1a1a]">
              {services.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-6 text-center font-mono text-[#858585]">
                    Waiting for telemetry stream...
                  </td>
                </tr>
              ) : (
                services.map((s) => (
                  <tr key={s.service} className="hover:bg-[#101010] transition-colors">
                    <td className="px-4 py-3 font-semibold capitalize text-[#F5F5F5]">
                      {s.service}
                    </td>
                    <td className="px-4 py-3">
                      <HealthBadge health={s.health} statusOverride={s.current_health_status} />
                    </td>
                    <td className="px-4 py-3 font-mono text-[#00D9FF]">
                      {s.version} <span className="text-[#858585]">/ {s.config_revision}</span>
                    </td>
                    <td className="px-4 py-3 font-mono text-[#858585]">
                      {s.depends_on.length ? s.depends_on.join(", ") : "—"}
                    </td>
                    <td className="px-4 py-3 font-mono text-[#F5F5F5]">
                      {s.recent_requests ?? 0} / {s.requests}
                    </td>
                    <td className="px-4 py-3 font-mono text-[#F5F5F5]">
                      {s.recent_p95_ms !== null && s.recent_p95_ms !== undefined
                        ? `${s.recent_p95_ms.toFixed(0)}ms`
                        : "—"}{" "}
                      /{" "}
                      <span className="text-[#858585]">
                        {s.p95_ms !== null ? `${s.p95_ms.toFixed(0)}ms` : "—"}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono text-[#F5F5F5]">
                      {s.recent_error_rate !== null && s.recent_error_rate !== undefined
                        ? `${(s.recent_error_rate * 100).toFixed(1)}%`
                        : "—"}{" "}
                      /{" "}
                      <span className="text-[#858585]">
                        {s.error_rate !== null ? `${(s.error_rate * 100).toFixed(1)}%` : "—"}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono text-[#858585]">
                      {s.cpu_pct !== null ? `${s.cpu_pct.toFixed(1)}%` : "—"} ·{" "}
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

function ChartCard({
  title,
  subtitle,
  icon,
  empty,
  children,
}: {
  title: string;
  subtitle: string;
  icon: React.ReactNode;
  empty: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="sl-card p-5 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold text-[#F5F5F5] flex items-center gap-1.5">
            {icon}
            {title}
          </h3>
          <p className="text-[11px] text-[#858585]">{subtitle}</p>
        </div>
      </div>
      <div className="h-52">
        {empty ? (
          <div className="h-full sl-surface-well flex items-center justify-center text-xs font-mono text-[#858585]">
            Collecting live metrics buffer...
          </div>
        ) : (
          children
        )}
      </div>
    </div>
  );
}
