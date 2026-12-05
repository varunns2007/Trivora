import React from "react";
import type { HealthState, IncidentState, PlanSource } from "../types/api";

export function HealthBadge({ health }: { health: HealthState }) {
  const styles: Record<HealthState, string> = {
    up: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    down: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    unknown: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  };
  const dot: Record<HealthState, string> = {
    up: "bg-emerald-400",
    down: "bg-rose-400 animate-pulse",
    unknown: "bg-amber-400",
  };
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium border ${styles[health]}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${dot[health]}`} />
      {health.toUpperCase()}
    </span>
  );
}

export function IncidentStateBadge({ state }: { state: IncidentState }) {
  const styles: Record<IncidentState, string> = {
    DETECTED: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    INVESTIGATING: "bg-purple-500/15 text-purple-300 border-purple-500/30",
    AWAITING_APPROVAL: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    EXECUTING: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
    VERIFYING: "bg-teal-500/15 text-teal-300 border-teal-500/30",
    RECOVERY_FAILED: "bg-rose-600/20 text-rose-200 border-rose-500/40",
    RESOLVED: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    ESCALATED: "bg-amber-600/20 text-amber-200 border-amber-500/40",
  };
  return (
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-md text-xs font-semibold border tracking-wide ${styles[state]}`}>
      {state}
    </span>
  );
}

export function SourceBadge({ source }: { source: PlanSource }) {
  const styles: Record<PlanSource, string> = {
    l1: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
    l2: "bg-teal-500/15 text-teal-300 border-teal-500/30",
    specialist: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
    gemini: "bg-purple-500/15 text-purple-300 border-purple-500/30",
    fallback: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  };
  const labels: Record<PlanSource, string> = {
    l1: "L1 Cache",
    l2: "L2 Similarity",
    specialist: "Specialist",
    gemini: "Gemini RCA",
    fallback: "Fallback",
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium border ${styles[source]}`}>
      {labels[source]}
    </span>
  );
}
