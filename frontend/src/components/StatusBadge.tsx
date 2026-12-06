import React from "react";
import type { HealthState, IncidentState, PlanSource } from "../types/api";

export function HealthBadge({
  health,
  statusOverride,
}: {
  health: HealthState;
  statusOverride?: "healthy" | "degraded" | "down";
}) {
  const effective =
    statusOverride === "down"
      ? "down"
      : statusOverride === "degraded"
      ? "unknown"
      : statusOverride === "healthy"
      ? "up"
      : health;

  const styles: Record<HealthState, string> = {
    up: "bg-[#00E59B]/10 text-[#00E59B] border-[#00E59B]/30",
    down: "bg-[#FF4057]/12 text-[#FF4057] border-[#FF4057]/35",
    unknown: "bg-[#FFB020]/12 text-[#FFB020] border-[#FFB020]/35",
  };
  const dot: Record<HealthState, string> = {
    up: "bg-[#00E59B]",
    down: "bg-[#FF4057] animate-pulse",
    unknown: "bg-[#FFB020]",
  };
  const label =
    statusOverride === "degraded"
      ? "DEGRADED"
      : statusOverride === "healthy"
      ? "HEALTHY"
      : effective.toUpperCase();

  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-medium border ${styles[effective]}`}
    >
      <span className={`w-1.5 h-1.5 rounded-full ${dot[effective]}`} />
      {label}
    </span>
  );
}

export function IncidentStateBadge({ state }: { state: IncidentState }) {
  const styles: Record<IncidentState, string> = {
    DETECTED: "bg-[#FF4057]/12 text-[#FF4057] border-[#FF4057]/35",
    INVESTIGATING: "bg-[#A78BFA]/12 text-[#A78BFA] border-[#A78BFA]/35",
    AWAITING_APPROVAL: "bg-[#FFB020]/14 text-[#FFB020] border-[#FFB020]/40",
    EXECUTING: "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/35",
    VERIFYING: "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/35",
    RECOVERY_FAILED: "bg-[#FF4057]/18 text-[#FF4057] border-[#FF4057]/45",
    RESOLVED: "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35",
    ESCALATED: "bg-[#FFB020]/15 text-[#FFB020] border-[#FFB020]/40",
  };
  return (
    <span
      className={`inline-flex items-center px-2.5 py-0.5 rounded text-[11px] font-mono font-semibold border tracking-wide ${styles[state]}`}
    >
      {state}
    </span>
  );
}

export function SourceBadge({ source }: { source: PlanSource }) {
  const styles: Record<PlanSource, string> = {
    l1: "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/35",
    l2: "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35",
    specialist: "bg-[#4285FF]/12 text-[#4285FF] border-[#4285FF]/35",
    gemini: "bg-[#A78BFA]/14 text-[#A78BFA] border-[#A78BFA]/35",
    fallback: "bg-[#FFB020]/14 text-[#FFB020] border-[#FFB020]/35",
  };
  const labels: Record<PlanSource, string> = {
    l1: "L1 Cache",
    l2: "L2 Similarity",
    specialist: "Deterministic",
    gemini: "Gemini RCA",
    fallback: "Fallback",
  };
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono font-medium border ${styles[source]}`}
    >
      {labels[source]}
    </span>
  );
}
