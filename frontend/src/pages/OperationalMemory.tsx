import React from "react";
import { CheckCircle2, Database, Layers, XCircle } from "lucide-react";
import type { EventRecord, MemorySnapshot } from "../types/api";

interface Props {
  memory: MemorySnapshot | null;
  events: EventRecord[];
}

export function OperationalMemory({ memory, events }: Props) {
  const memEvents = events.filter((e) =>
    ["cache_promoted", "cache_invalidated", "negative_memory_recorded", "memory_lookup"].includes(
      e.type
    )
  );

  return (
    <div className="space-y-6">
      {/* Tier Overview */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-4">
          <div className="text-xs text-slate-400 flex items-center gap-2">
            <Layers className="w-4 h-4 text-cyan-400" />
            L1 Exact Incident Cache
          </div>
          <div className="text-xl font-bold text-slate-100 mt-1">
            {memory?.l1_entries.length ?? 0} / {memory?.l1_maxsize ?? 256}
          </div>
          <div className="text-[11px] text-slate-500 mt-1">
            TTL: {memory?.l1_ttl_seconds ?? 900}s · Hits: {memory?.counters?.l1_hits ?? 0} · Misses:{" "}
            {memory?.counters?.l1_misses ?? 0}
          </div>
        </div>

        <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-4">
          <div className="text-xs text-slate-400 flex items-center gap-2">
            <Database className="w-4 h-4 text-teal-400" />
            L2 Similarity Memory
          </div>
          <div className="text-xl font-bold text-slate-100 mt-1">
            Cosine ≥ {(memory?.l2_threshold ?? 0.9).toFixed(2)}
          </div>
          <div className="text-[11px] text-slate-500 mt-1">
            Advisory candidates · Hits: {memory?.counters?.l2_hits ?? 0} · Misses:{" "}
            {memory?.counters?.l2_misses ?? 0}
          </div>
        </div>

        <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-4">
          <div className="text-xs text-slate-400 flex items-center gap-2">
            <Database className="w-4 h-4 text-purple-400" />
            L3 Persistent SQLite Knowledge
          </div>
          <div className="text-xl font-bold text-slate-100 mt-1">
            {memory?.l3_entries.length ?? 0} Records
          </div>
          <div className="text-[11px] text-slate-500 mt-1">
            Promotion Policy: <span className="font-mono text-cyan-300">{memory?.policy || "mvp"}</span>
          </div>
        </div>
      </div>

      {/* Context Validation Explanations */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
        <h2 className="text-sm font-semibold text-slate-100 mb-3">
          Context Validation &amp; Historical Acceptance Decisions
        </h2>
        {!memory?.recent_validations?.length ? (
          <div className="text-xs text-slate-500">
            No historical context validations recorded yet.
          </div>
        ) : (
          <div className="space-y-2">
            {memory.recent_validations.map((v, idx) => (
              <div
                key={`${v.incident_id}-${idx}`}
                className="flex items-start justify-between gap-3 text-xs bg-[#060b14] rounded-lg px-3.5 py-2.5 border border-slate-800"
              >
                <div className="flex items-start gap-2.5">
                  {v.accepted ? (
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                  ) : (
                    <XCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                  )}
                  <div>
                    <div className="font-medium text-slate-200">
                      {v.tier.toUpperCase()} {v.accepted ? "Accepted" : "Rejected"} ·{" "}
                      <span className="font-mono text-cyan-300">{v.action_key}</span>
                    </div>
                    <div className="text-slate-400 mt-0.5">{v.reason}</div>
                  </div>
                </div>
                <div className="text-right font-mono text-[11px] text-slate-500 shrink-0">
                  trust: {v.trust_score}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* L3 Knowledge Table (Positive & Negative Memory) */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-800">
          <h3 className="text-sm font-semibold text-slate-100">
            L3 Operational Knowledge Store (Positive &amp; Negative Memory)
          </h3>
          <p className="text-[11px] text-slate-400 mt-0.5">
            Reliability score T = (S + 1) / (S + F + 2) reflects verified operational history, not calibrated probability.
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="bg-[#060b14] text-slate-400 uppercase text-[11px]">
              <tr>
                <th className="px-4 py-3">Service / Ver</th>
                <th className="px-4 py-3">Action Key</th>
                <th className="px-4 py-3">Successes</th>
                <th className="px-4 py-3">Failures</th>
                <th className="px-4 py-3">Trust Score</th>
                <th className="px-4 py-3">Last Outcome</th>
                <th className="px-4 py-3">Fingerprint</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {!memory?.l3_entries?.length ? (
                <tr>
                  <td colSpan={7} className="px-4 py-6 text-center text-slate-500">
                    No persisted recovery knowledge yet.
                  </td>
                </tr>
              ) : (
                memory.l3_entries.map((entry) => (
                  <tr key={`${entry.fingerprint}-${entry.action_key}`} className="hover:bg-slate-900/40">
                    <td className="px-4 py-3 font-medium text-slate-200 capitalize">
                      {entry.service} <span className="font-mono text-slate-400">({entry.version})</span>
                    </td>
                    <td className="px-4 py-3 font-mono text-cyan-300">{entry.action_key}</td>
                    <td className="px-4 py-3 font-mono text-emerald-300">{entry.successes}</td>
                    <td className="px-4 py-3 font-mono text-rose-300">{entry.failures}</td>
                    <td className="px-4 py-3 font-mono text-slate-200">{entry.trust_score.toFixed(2)}</td>
                    <td className="px-4 py-3">
                      <span
                        className={`px-2 py-0.5 rounded text-[11px] font-medium ${
                          entry.last_outcome === "success"
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-rose-500/15 text-rose-300"
                        }`}
                      >
                        {entry.last_outcome}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-500">
                      {entry.fingerprint.slice(0, 12)}…
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Promotion / Invalidation History */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
        <h3 className="text-sm font-semibold text-slate-100 mb-3">
          Cache Promotion &amp; Invalidation Events
        </h3>
        {memEvents.length === 0 ? (
          <div className="text-xs text-slate-500">No memory lifecycle events yet.</div>
        ) : (
          <div className="space-y-1.5 max-h-56 overflow-y-auto">
            {memEvents.map((ev) => (
              <div
                key={ev.seq}
                className="flex items-center justify-between gap-3 text-xs bg-[#060b14] rounded-lg px-3 py-2 border border-slate-800"
              >
                <div className="min-w-0">
                  <span className="font-mono text-teal-300 mr-2">{ev.type}</span>
                  <span className="text-slate-300">{JSON.stringify(ev.detail)}</span>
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
