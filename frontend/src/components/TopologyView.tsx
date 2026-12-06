import React, { useEffect, useMemo, useState } from "react";
import {
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  getSmoothStepPath,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { Cpu, HardDrive, Server, ShieldAlert, ShieldCheck, X } from "lucide-react";
import type {
  Incident,
  IncidentDetailResponse,
  ServiceId,
  Telemetry,
} from "../types/api";
import { HealthBadge } from "./StatusBadge";

interface Props {
  services: Telemetry[];
  activeIncident?: Incident | null;
  selectedDetail?: IncidentDetailResponse | null;
  compact?: boolean;
}

const ORDER: ServiceId[] = ["gateway", "orders", "inventory"];

interface ServiceNodeData extends Record<string, unknown> {
  svcId: ServiceId;
  telemetry?: Telemetry;
  role: "healthy" | "root" | "affected" | "recovering" | "resolved";
  actionLabel?: string;
  probeProgress?: string;
  recoverySummary?: string;
  isSelected: boolean;
}

function ServiceMeshNode({ data }: NodeProps<Node<ServiceNodeData>>) {
  const s = data.telemetry;
  const recentErr =
    s?.recent_requests && s.recent_requests > 0 && s.recent_error_rate !== undefined
      ? s.recent_error_rate
      : s?.error_rate;
  const recentP95 =
    s?.recent_requests && s.recent_requests > 0 && s.recent_p95_ms !== undefined
      ? s.recent_p95_ms
      : s?.p95_ms;

  const roleStyles: Record<ServiceNodeData["role"], string> = {
    healthy: "border-[#202020] hover:border-[#00D9FF]/50",
    root: "border-[#FF4057] sl-root-pulse",
    affected: "border-[#FFB020]/70 shadow-[0_0_18px_rgba(255,176,32,0.12)]",
    recovering: "border-[#00D9FF]/80 shadow-[0_0_20px_rgba(0,217,255,0.16)]",
    resolved: "border-[#00E59B]/60 shadow-[0_0_18px_rgba(0,229,155,0.1)]",
  };

  const roleBadge: Record<ServiceNodeData["role"], { text: string; cls: string } | null> = {
    healthy: null,
    root: {
      text: "ROOT CAUSE",
      cls: "bg-[#FF4057]/15 text-[#FF4057] border-[#FF4057]/40",
    },
    affected: {
      text: "UPSTREAM IMPACT",
      cls: "bg-[#FFB020]/15 text-[#FFB020] border-[#FFB020]/40",
    },
    recovering: {
      text: "RECOVERING",
      cls: "bg-[#00D9FF]/15 text-[#00D9FF] border-[#00D9FF]/40",
    },
    resolved: {
      text: "VERIFIED HEALTHY",
      cls: "bg-[#00E59B]/15 text-[#00E59B] border-[#00E59B]/40",
    },
  };

  const badge = roleBadge[data.role];

  return (
    <div
      className={`w-[265px] rounded-xl bg-[#090909] border p-3.5 transition-colors cursor-pointer ${
        roleStyles[data.role]
      } ${data.isSelected ? "ring-1 ring-[#00D9FF]" : ""}`}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!w-2 !h-2 !bg-[#00D9FF] !border-[#000000]"
      />
      <Handle
        type="source"
        position={Position.Right}
        className="!w-2 !h-2 !bg-[#00D9FF] !border-[#000000]"
      />

      <div className="flex items-start justify-between gap-2 mb-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <div className="p-1.5 rounded-lg bg-[#101010] border border-[#202020] text-[#00D9FF]">
            <Server className="w-3.5 h-3.5" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span className="font-semibold text-xs text-[#F5F5F5] capitalize">
                {data.svcId}
              </span>
              <span
                className={`text-[10px] px-1.5 py-0.5 rounded font-mono border ${
                  s?.version && s.version !== "v1"
                    ? "bg-[#FFB020]/15 text-[#FFB020] border-[#FFB020]/40"
                    : "bg-[#101010] text-[#858585] border-[#202020]"
                }`}
              >
                {s?.version || "—"}
              </span>
            </div>
            <div className="text-[10px] font-mono text-[#858585] truncate">
              rev: {s?.config_revision || "demo-1"}
            </div>
          </div>
        </div>
        {s ? (
          <HealthBadge health={s.health} statusOverride={s.current_health_status} />
        ) : (
          <HealthBadge health="unknown" />
        )}
      </div>

      <div className="grid grid-cols-3 gap-1.5 text-[11px]">
        <div className="sl-surface-well px-2 py-1.5">
          <div className="text-[9px] text-[#858585] uppercase">RPS</div>
          <div className="font-mono text-[#F5F5F5] mt-0.5">
            {s?.rps !== null && s?.rps !== undefined ? s.rps.toFixed(1) : "—"}
          </div>
        </div>
        <div className="sl-surface-well px-2 py-1.5">
          <div className="text-[9px] text-[#858585] uppercase">p95</div>
          <div
            className={`font-mono mt-0.5 ${
              (recentP95 ?? 0) > 400 ? "text-[#FFB020]" : "text-[#F5F5F5]"
            }`}
          >
            {recentP95 !== null && recentP95 !== undefined ? `${recentP95.toFixed(0)}ms` : "—"}
          </div>
        </div>
        <div className="sl-surface-well px-2 py-1.5">
          <div className="text-[9px] text-[#858585] uppercase">Err 6s/30s</div>
          <div
            className={`font-mono mt-0.5 truncate ${
              (recentErr ?? 0) > 0.1 ? "text-[#FF4057]" : "text-[#F5F5F5]"
            }`}
          >
            {recentErr !== null && recentErr !== undefined
              ? `${(recentErr * 100).toFixed(0)}%`
              : "—"}
            <span className="text-[9px] text-[#858585]">
              /
              {s?.error_rate !== null && s?.error_rate !== undefined
                ? `${(s.error_rate * 100).toFixed(0)}%`
                : "—"}
            </span>
          </div>
        </div>
      </div>

      <div className="mt-2 pt-2 border-t border-[#1b1b1b] flex items-center justify-between text-[10px] font-mono text-[#858585]">
        <span className="inline-flex items-center gap-1">
          <Cpu className="w-3 h-3 text-[#00D9FF]" />
          {s?.cpu_pct !== null && s?.cpu_pct !== undefined ? `${s.cpu_pct.toFixed(1)}%` : "—"}
        </span>
        <span className="inline-flex items-center gap-1">
          <HardDrive className="w-3 h-3 text-[#A78BFA]" />
          {s?.memory_mb !== null && s?.memory_mb !== undefined
            ? `${s.memory_mb.toFixed(0)}MB`
            : "—"}
        </span>
      </div>

      {(badge || data.actionLabel || data.recoverySummary) && (
        <div className="mt-2 pt-2 border-t border-[#1b1b1b] space-y-1">
          {badge && (
            <div className="flex items-center justify-between gap-1.5">
              <span className={`text-[9px] font-mono font-semibold px-1.5 py-0.5 rounded border ${badge.cls}`}>
                {badge.text}
              </span>
              {data.probeProgress && (
                <span className="text-[10px] font-mono text-[#00D9FF]">{data.probeProgress}</span>
              )}
            </div>
          )}
          {data.actionLabel && (
            <div className="text-[10px] font-mono text-[#00D9FF] truncate">{data.actionLabel}</div>
          )}
          {data.recoverySummary && (
            <div className="text-[10px] font-mono text-[#00E59B] truncate">
              {data.recoverySummary}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

interface DependencyEdgeData extends Record<string, unknown> {
  propagatingError: boolean;
  recovering: boolean;
  label: string;
}

function DependencyEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
}: EdgeProps<Edge<DependencyEdgeData>>) {
  const [edgePath, labelX, labelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  const isErr = Boolean(data?.propagatingError);
  const isRec = Boolean(data?.recovering);
  const stroke = isErr ? "#FF4057" : isRec ? "#00D9FF" : "#2a3b45";

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          stroke,
          strokeWidth: isErr ? 2 : 1.5,
        }}
        className={isErr ? "sl-edge-reverse" : "sl-edge-flow"}
      />
      <EdgeLabelRenderer>
        <div
          style={{
            transform: `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`,
          }}
          className={`nodrag nopan pointer-events-none absolute px-1.5 py-0.5 rounded text-[9px] font-mono border ${
            isErr
              ? "bg-[#FF4057]/15 text-[#FF4057] border-[#FF4057]/40"
              : isRec
              ? "bg-[#00D9FF]/15 text-[#00D9FF] border-[#00D9FF]/35"
              : "bg-[#050505] text-[#858585] border-[#202020]"
          }`}
        >
          {data?.label}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

const nodeTypes = { serviceMesh: ServiceMeshNode };
const edgeTypes = { dependencyEdge: DependencyEdge };

export function TopologyView({
  services,
  activeIncident,
  selectedDetail,
  compact = false,
}: Props) {
  const [selectedService, setSelectedService] = useState<ServiceId | null>(null);
  const [narrowLayout, setNarrowLayout] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth < 960 : false
  );

  useEffect(() => {
    const onResize = () => setNarrowLayout(window.innerWidth < 960);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const byId = useMemo(
    () =>
      Object.fromEntries(services.map((s) => [s.service, s])) as Record<
        ServiceId,
        Telemetry | undefined
      >,
    [services]
  );

  const focusIncident = activeIncident || selectedDetail?.incident || null;
  const focusIsActive = Boolean(activeIncident);
  const focusIsRecovering =
    focusIsActive &&
    (activeIncident?.state === "EXECUTING" || activeIncident?.state === "VERIFYING");
  const focusIsResolved =
    !focusIsActive &&
    selectedDetail?.incident?.state === "RESOLVED" &&
    Boolean(selectedDetail.latency_breakdown);

  const affectedSet = useMemo(
    () => new Set(focusIncident?.affected_services || []),
    [focusIncident]
  );

  const nodes = useMemo<Array<Node<ServiceNodeData>>>(() => {
    return ORDER.map((svcId, idx) => {
      const s = byId[svcId];
      const isRoot = focusIncident?.root_service === svcId;
      const isAffected = affectedSet.has(svcId) && !isRoot;

      let role: ServiceNodeData["role"] = "healthy";
      if (focusIsActive) {
        if (isRoot) {
          role = focusIsRecovering ? "recovering" : "root";
        } else if (isAffected || (s?.current_health_status && s.current_health_status !== "healthy")) {
          role = "affected";
        }
      } else if (s?.current_health_status === "down") {
        role = "root";
      } else if (s?.current_health_status === "degraded") {
        role = "affected";
      } else if (focusIsResolved && isRoot) {
        role = "resolved";
      }

      const plan = selectedDetail?.plan;
      const att = selectedDetail?.attempts?.[selectedDetail.attempts.length - 1];
      const lb = selectedDetail?.latency_breakdown;
      const samples = att?.verification?.samples;
      const probeProgress =
        focusIsRecovering && samples
          ? `${samples.filter((x) => x.ok).length}/${samples.length} probes`
          : undefined;

      const actionLabel =
        focusIsRecovering && isRoot && plan
          ? `${plan.action.type}(${plan.action.service}${
              plan.action.target_version ? `→${plan.action.target_version}` : ""
            })`
          : undefined;

      const recoverySummary =
        focusIsResolved && isRoot && lb && s?.current_health_status === "healthy"
          ? `${(lb.total_recovery_ms / 1000).toFixed(2)}s · ${lb.intelligence_source} · ${lb.post_recovery_status}`
          : undefined;

      const position = narrowLayout
        ? { x: 16, y: idx * 195 + 12 }
        : { x: idx * 330 + 20, y: 24 };

      return {
        id: svcId,
        type: "serviceMesh",
        position,
        draggable: false,
        selectable: true,
        data: {
          svcId,
          telemetry: s,
          role,
          actionLabel,
          probeProgress,
          recoverySummary,
          isSelected: selectedService === svcId,
        },
      };
    });
  }, [
    byId,
    focusIncident,
    focusIsActive,
    focusIsRecovering,
    focusIsResolved,
    affectedSet,
    selectedDetail,
    selectedService,
    narrowLayout,
  ]);

  const edges = useMemo<Array<Edge<DependencyEdgeData>>>(() => {
    const ordersDown =
      focusIsActive &&
      (focusIncident?.root_service === "orders" || focusIncident?.root_service === "inventory");
    const invDown = focusIsActive && focusIncident?.root_service === "inventory";

    return [
      {
        id: "gateway-orders",
        source: "gateway",
        target: "orders",
        type: "dependencyEdge",
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: ordersDown ? "#FF4057" : "#00D9FF",
          width: 14,
          height: 14,
        },
        data: {
          propagatingError: Boolean(ordersDown && !focusIsRecovering),
          recovering: Boolean(ordersDown && focusIsRecovering),
          label: ordersDown ? "← impact: HTTP 502/503" : "HTTP /work →",
        },
      },
      {
        id: "orders-inventory",
        source: "orders",
        target: "inventory",
        type: "dependencyEdge",
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: invDown ? "#FF4057" : "#00D9FF",
          width: 14,
          height: 14,
        },
        data: {
          propagatingError: Boolean(invDown && !focusIsRecovering),
          recovering: Boolean(invDown && focusIsRecovering),
          label: invDown ? "← dependency unreachable" : "HTTP /work →",
        },
      },
    ];
  }, [focusIsActive, focusIncident, focusIsRecovering]);

  const inspectedTelemetry = selectedService ? byId[selectedService] : null;

  return (
    <div className="space-y-3">
      <div
        className={`w-full rounded-xl bg-[#050505] border border-[#202020] overflow-hidden ${
          narrowLayout ? "h-[600px]" : compact ? "h-[245px]" : "h-[275px]"
        }`}
      >
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          fitView
          fitViewOptions={{ padding: 0.14 }}
          nodesDraggable={false}
          nodesConnectable={false}
          panOnScroll={false}
          zoomOnScroll={false}
          onNodeClick={(_, node) =>
            setSelectedService((prev) =>
              prev === (node.id as ServiceId) ? null : (node.id as ServiceId)
            )
          }
        >
          <Controls showInteractive={false} position="bottom-right" />
        </ReactFlow>
      </div>

      {/* Inline Service Evidence & Telemetry Inspector on Click */}
      {selectedService && inspectedTelemetry && (
        <div className="sl-card-elevated p-4 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs">
              {focusIncident?.root_service === selectedService ? (
                <ShieldAlert className="w-4 h-4 text-[#FF4057]" />
              ) : (
                <ShieldCheck className="w-4 h-4 text-[#00D9FF]" />
              )}
              <span className="font-semibold capitalize text-[#F5F5F5]">
                {selectedService} Inspector
              </span>
              <span className="font-mono text-[11px] text-[#858585]">
                {inspectedTelemetry.version} · {inspectedTelemetry.config_revision}
              </span>
            </div>
            <button
              type="button"
              onClick={() => setSelectedService(null)}
              className="p-1 rounded hover:bg-[#1a1a1a] text-[#858585] hover:text-[#F5F5F5]"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
            <div className="sl-surface-well p-2">
              <div className="text-[#858585]">Recent Window (6s)</div>
              <div className="font-mono text-[#F5F5F5] mt-0.5">
                {inspectedTelemetry.recent_requests ?? 0} req ·{" "}
                {inspectedTelemetry.recent_error_rate !== null &&
                inspectedTelemetry.recent_error_rate !== undefined
                  ? `${(inspectedTelemetry.recent_error_rate * 100).toFixed(1)}% err`
                  : "—"}
              </div>
            </div>
            <div className="sl-surface-well p-2">
              <div className="text-[#858585]">Historical (30s)</div>
              <div className="font-mono text-[#F5F5F5] mt-0.5">
                {inspectedTelemetry.requests} req ·{" "}
                {inspectedTelemetry.error_rate !== null
                  ? `${(inspectedTelemetry.error_rate * 100).toFixed(1)}% err`
                  : "—"}
              </div>
            </div>
            <div className="sl-surface-well p-2">
              <div className="text-[#858585]">Consecutive OK</div>
              <div className="font-mono text-[#00E59B] mt-0.5">
                {inspectedTelemetry.consecutive_ok ?? 0} requests
              </div>
            </div>
            <div className="sl-surface-well p-2">
              <div className="text-[#858585]">Dependencies</div>
              <div className="font-mono text-[#00D9FF] mt-0.5">
                {inspectedTelemetry.depends_on.length
                  ? inspectedTelemetry.depends_on.join(", ")
                  : "Leaf node"}
              </div>
            </div>
          </div>

          {inspectedTelemetry.log_signatures.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {inspectedTelemetry.log_signatures.map((sig) => {
                const isRecent = (inspectedTelemetry.recent_log_signatures || []).includes(sig);
                return (
                  <span
                    key={sig}
                    className={`text-[10px] font-mono px-2 py-0.5 rounded border ${
                      isRecent
                        ? "bg-[#FF4057]/12 text-[#FF4057] border-[#FF4057]/35"
                        : "bg-[#090909] text-[#858585] border-[#202020]"
                    }`}
                  >
                    {sig}
                    {!isRecent ? " (residual)" : ""}
                  </span>
                );
              })}
            </div>
          )}

          {focusIncident &&
            (focusIncident.root_service === selectedService ||
              focusIncident.affected_services.includes(selectedService)) && (
              <div className="text-[11px] text-[#858585] border-t border-[#202020] pt-2">
                Active Incident Evidence:{" "}
                <span className="text-[#F5F5F5]">
                  {focusIncident.evidence.map((e) => `[${e.id}] ${e.detail}`).join(" · ")}
                </span>
              </div>
            )}
        </div>
      )}
    </div>
  );
}
