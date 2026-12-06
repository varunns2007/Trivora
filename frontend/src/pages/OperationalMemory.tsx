import React, { useMemo, useState } from "react";
import { motion } from "framer-motion";
import { CheckCircle2, Cpu, Database, Layers, ShieldAlert, XCircle } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { EventRecord, Incident, MemoryEntry, MemorySnapshot } from "../types/api";

interface Props {
  memory: MemorySnapshot | null;
  events: EventRecord[];
  incidents?: Incident[];
}

export function OperationalMemory({ memory, events }: Props) {
  const [selectedL1, setSelectedL1] = useState<MemoryEntry | null>(null);

  const ttlSeconds = memory?.l1_ttl_seconds ?? 3600;
  const maxSlots = memory?.l1_maxsize ?? 256;

  // Filter out expired entries accurately and calculate genuine remaining TTL
  const activeL1Entries = useMemo(() => {
    const now = Date.now();
    return (memory?.l1_entries || [])
      .map((entry) => {
        const updatedMs = Date.parse(entry.updated_at);
        const ageS = Number.isNaN(updatedMs) ? 0 : Math.max(0, (now - updatedMs) / 1000);
        const remainingS = Math.max(0, Math.round(ttlSeconds - ageS));
        return { ...entry, remainingS };
      })
      .filter((e) => e.remainingS > 0);
  }, [memory, ttlSeconds]);

  const l2Validations = useMemo(
    () => (memory?.recent_validations || []).filter((v) => v.tier === "l2"),
    [memory]
  );

  const memEvents = events.filter((e) =>
    ["cache_promoted", "cache_invalidated", "negative_memory_recorded", "memory_lookup"].includes(
      e.type
    )
  );

  const recentHitCount = (memory?.counters?.l1_hits ?? 0) + (memory?.counters?.l2_hits ?? 0);
  const displayCellCount = Math.min(maxSlots, 64);

  return (
    <div className="space-y-5">
      {/* CPU-Inspired Memory Hierarchy & Flow Pipeline */}
      <div className="sl-card p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
              <Cpu className="w-4 h-4 text-[#00D9FF]" />
              Hierarchical Operational Memory Architecture (L1 / L2 / L3)
            </h2>
            <p className="text-xs text-[#858585]">
              CPU-inspired cache hierarchy promoting verified recoveries while guarding against stale context and delayed relapse.
            </p>
          </div>
          <span className="text-[11px] font-mono px-2.5 py-1 rounded bg-[#00E59B]/10 text-[#00E59B] border border-[#00E59B]/30">
            Policy: {(memory?.policy || "mvp").toUpperCase()} · {recentHitCount} Total Cache Hits
          </span>
        </div>

        {/* Visual Memory Flow Diagram */}
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3 text-xs">
          <FlowStage
            step="1. Verified Recovery"
            detail="All 6 probes pass & post-recovery safety check confirms stability"
            accent="#00E59B"
          />
          <FlowStage
            step="2. L3 Persistent Store"
            detail={`SQLite durable records (${memory?.l3_entries?.length ?? 0} rows) · S/F trust scoring`}
            accent="#A78BFA"
          />
          <FlowStage
            step="3. Policy-Eligible L1"
            detail={`${activeL1Entries.length}/${maxSlots} live slots · TTL ${ttlSeconds}s`}
            accent="#00D9FF"
          />
          <FlowStage
            step="4. Negative / Relapse Gate"
            detail="Failed recovery or 35s relapse invalidates L1 & penalizes trust"
            accent="#FF4057"
          />
        </div>
      </div>

      {/* Three Tier Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="sl-card p-4 space-y-1">
          <div className="text-xs text-[#858585] flex items-center gap-2">
            <Layers className="w-4 h-4 text-[#00D9FF]" />
            L1 Exact Incident Cache
          </div>
          <div className="text-xl font-mono font-semibold text-[#F5F5F5]">
            {activeL1Entries.length} / {maxSlots}
          </div>
          <div className="text-[11px] font-mono text-[#858585]">
            TTL {ttlSeconds}s · Hits <span className="text-[#00E59B]">{memory?.counters?.l1_hits ?? 0}</span> · Misses{" "}
            {memory?.counters?.l1_misses ?? 0}
          </div>
        </div>

        <div className="sl-card p-4 space-y-1">
          <div className="text-xs text-[#858585] flex items-center gap-2">
            <Database className="w-4 h-4 text-[#00E59B]" />
            L2 Cosine Similarity Memory
          </div>
          <div className="text-xl font-mono font-semibold text-[#F5F5F5]">
            Threshold ≥ {(memory?.l2_threshold ?? 0.9).toFixed(2)}
          </div>
          <div className="text-[11px] font-mono text-[#858585]">
            Pre-filtered compatible candidates · Hits{" "}
            <span className="text-[#00E59B]">{memory?.counters?.l2_hits ?? 0}</span> · Misses{" "}
            {memory?.counters?.l2_misses ?? 0}
          </div>
        </div>

        <div className="sl-card p-4 space-y-1">
          <div className="text-xs text-[#858585] flex items-center gap-2">
            <Database className="w-4 h-4 text-[#A78BFA]" />
            L3 Persistent SQLite Knowledge
          </div>
          <div className="text-xl font-mono font-semibold text-[#F5F5F5]">
            {memory?.l3_entries?.length ?? 0} Records
          </div>
          <div className="text-[11px] font-mono text-[#858585]">
            Positive &amp; Negative Memory · Trust T = (S+1)/(S+F+2)
          </div>
        </div>
      </div>

      {/* L1 Visual Cache Cell Grid + Entry Inspector */}
      <div className="sl-card p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-[#F5F5F5]">
              L1 Cache Occupancy Matrix ({displayCellCount} visible cells of {maxSlots} slots)
            </h3>
            <p className="text-xs text-[#858585]">
              Only active, non-expired entries are rendered as occupied. Click any glowing cell to inspect fingerprint, action, trust score, and remaining TTL.
            </p>
          </div>
          <div className="flex items-center gap-3 text-[10px] font-mono text-[#858585]">
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm bg-[#00D9FF]" /> Active Validated Slot
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm bg-[#141414] border border-[#262626]" /> Empty Slot
            </span>
          </div>
        </div>

        <div className="grid grid-cols-8 sm:grid-cols-16 gap-1.5">
          {Array.from({ length: displayCellCount }).map((_, idx) => {
            const entry = activeL1Entries[idx];
            const isSel = entry && selectedL1?.fingerprint === entry.fingerprint;
            return (
              <motion.button
                key={idx}
                type="button"
                disabled={!entry}
                initial={entry ? { scale: 0.92, opacity: 0.7 } : false}
                animate={entry ? { scale: 1, opacity: 1 } : {}}
                transition={{ duration: 0.25 }}
                onClick={() => entry && setSelectedL1(entry)}
                title={
                  entry
                    ? `${entry.service} · ${entry.action_key} · trust=${entry.trust_score} · TTL=${entry.remainingS}s`
                    : `Slot #${idx + 1} (empty)`
                }
                className={`h-6 rounded border text-[9px] font-mono flex items-center justify-center transition-colors ${
                  entry
                    ? isSel
                      ? "bg-[#00E59B]/25 border-[#00E59B] text-[#00E59B]"
                      : "bg-[#00D9FF]/15 border-[#00D9FF]/50 text-[#00D9FF] hover:bg-[#00D9FF]/25"
                    : "bg-[#050505] border-[#1a1a1a] text-transparent cursor-default"
                }`}
              >
                {entry ? entry.service.slice(0, 3).toUpperCase() : "·"}
              </motion.button>
            );
          })}
        </div>

        {activeL1Entries.length === 0 ? (
          <div className="sl-surface-well p-4 text-xs font-mono text-[#858585] text-center">
            L1 cache currently empty — verified recoveries will populate slots automatically.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            {activeL1Entries.map((entry) => (
              <div
                key={entry.fingerprint}
                onClick={() => setSelectedL1(entry)}
                className={`sl-surface-well p-3.5 cursor-pointer transition-colors ${
                  selectedL1?.fingerprint === entry.fingerprint ? "border-[#00E59B]/60" : "hover:border-[#333333]"
                }`}
              >
                <div className="flex items-center justify-between gap-2 text-xs">
                  <span className="font-semibold capitalize text-[#F5F5F5]">
                    {entry.service}{" "}
                    <span className="font-mono text-[#00D9FF]">({entry.version})</span>
                  </span>
                  <span className="font-mono text-[11px] text-[#00E59B]">
                    TTL {entry.remainingS}s · T={entry.trust_score.toFixed(2)}
                  </span>
                </div>
                <div className="font-mono text-[11px] text-[#00D9FF] mt-1">{entry.action_key}</div>
                <div className="font-mono text-[10px] text-[#858585] truncate mt-1">
                  fp: {entry.fingerprint}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* L2 Similarity Candidates & Context Validations */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="sl-card p-5 space-y-3">
          <h3 className="text-sm font-semibold text-[#F5F5F5]">
            L2 Similarity Acceptance &amp; Trust Scores
          </h3>
          {l2Validations.length === 0 ? (
            <div className="sl-surface-well p-8 text-center text-xs font-mono text-[#858585]">
              No L2 similarity evaluations recorded yet. Trigger a varying-load repeat fault to observe L2 lookup.
            </div>
          ) : (
            <div className="h-52">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={l2Validations.map((v, i) => ({
                    idx: `#${i + 1} ${v.action_key.split(":")[1] || ""}`,
                    trust_pct: Number((v.trust_score * 100).toFixed(1)),
                    accepted: v.accepted,
                  }))}
                >
                  <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
                  <XAxis dataKey="idx" stroke="#858585" fontSize={10} />
                  <YAxis stroke="#858585" fontSize={10} domain={[0, 100]} unit="%" />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#090909",
                      borderColor: "#262626",
                      fontSize: "11px",
                    }}
                  />
                  <Bar dataKey="trust_pct" name="Candidate Trust %" radius={[4, 4, 0, 0]}>
                    {l2Validations.map((v, i) => (
                      <Cell key={i} fill={v.accepted ? "#00E59B" : "#FF4057"} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="sl-card p-5 space-y-3">
          <h3 className="text-sm font-semibold text-[#F5F5F5]">
            Context Validation &amp; Rejection Audit
          </h3>
          {!memory?.recent_validations?.length ? (
            <div className="text-xs font-mono text-[#858585]">
              No context validation records yet.
            </div>
          ) : (
            <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
              {memory.recent_validations.map((v, idx) => (
                <div
                  key={`${v.incident_id}-${idx}`}
                  className="flex items-start justify-between gap-3 text-xs sl-surface-well px-3 py-2"
                >
                  <div className="flex items-start gap-2">
                    {v.accepted ? (
                      <CheckCircle2 className="w-4 h-4 text-[#00E59B] shrink-0 mt-0.5" />
                    ) : (
                      <XCircle className="w-4 h-4 text-[#FF4057] shrink-0 mt-0.5" />
                    )}
                    <div>
                      <div className="font-mono text-[#F5F5F5]">
                        {v.tier.toUpperCase()} {v.accepted ? "ACCEPTED" : "REJECTED"} ·{" "}
                        <span className="text-[#00D9FF]">{v.action_key}</span>
                      </div>
                      <div className="text-[11px] text-[#858585] mt-0.5">{v.reason}</div>
                    </div>
                  </div>
                  <div className="font-mono text-[10px] text-[#858585] shrink-0">
                    T={v.trust_score}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* L3 Knowledge Table (Positive & Negative Memory) */}
      <div className="sl-card overflow-hidden">
        <div className="px-5 py-4 border-b border-[#202020] flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-[#F5F5F5]">
              L3 Persistent Operational Knowledge Store (Positive &amp; Negative Memory)
            </h3>
            <p className="text-[11px] text-[#858585] mt-0.5">
              Reliability score T = (S + 1) / (S + F + 2) reflects historical outcomes; negative memory blocks repeated failed actions.
            </p>
          </div>
          <span className="text-[11px] font-mono text-[#A78BFA]">
            {memory?.l3_entries?.filter((e) => e.last_outcome === "failure").length ?? 0} Negative Rows
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="bg-[#050505] text-[#858585] uppercase text-[10px] font-mono">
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
            <tbody className="divide-y divide-[#1a1a1a]">
              {!memory?.l3_entries?.length ? (
                <tr>
                  <td colSpan={7} className="px-4 py-6 text-center font-mono text-[#858585]">
                    No persisted recovery knowledge yet.
                  </td>
                </tr>
              ) : (
                memory.l3_entries.map((entry) => (
                  <tr key={`${entry.fingerprint}-${entry.action_key}`} className="hover:bg-[#101010]">
                    <td className="px-4 py-3 font-medium text-[#F5F5F5] capitalize">
                      {entry.service}{" "}
                      <span className="font-mono text-[#858585]">({entry.version})</span>
                    </td>
                    <td className="px-4 py-3 font-mono text-[#00D9FF]">{entry.action_key}</td>
                    <td className="px-4 py-3 font-mono text-[#00E59B]">{entry.successes}</td>
                    <td className="px-4 py-3 font-mono text-[#FF4057]">{entry.failures}</td>
                    <td className="px-4 py-3 font-mono text-[#F5F5F5]">
                      {entry.trust_score.toFixed(2)}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`px-2 py-0.5 rounded font-mono text-[10px] border ${
                          entry.last_outcome === "success"
                            ? "bg-[#00E59B]/10 text-[#00E59B] border-[#00E59B]/30"
                            : "bg-[#FF4057]/12 text-[#FF4057] border-[#FF4057]/35"
                        }`}
                      >
                        {entry.last_outcome}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono text-[#858585]">
                      {entry.fingerprint.slice(0, 14)}…
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Promotion / Invalidation Stream */}
      <div className="sl-card p-5">
        <h3 className="text-sm font-semibold text-[#F5F5F5] mb-3 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 text-[#00D9FF]" />
          Cache Promotion &amp; Relapse Invalidation Events
        </h3>
        {memEvents.length === 0 ? (
          <div className="text-xs font-mono text-[#858585]">No memory lifecycle events yet.</div>
        ) : (
          <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
            {memEvents.map((ev) => (
              <div
                key={ev.seq}
                className="flex items-center justify-between gap-3 text-xs sl-surface-well px-3 py-2"
              >
                <div className="min-w-0 font-mono">
                  <span
                    className={`mr-2 ${
                      ev.type.includes("invalidated") || ev.type.includes("negative")
                        ? "text-[#FF4057]"
                        : "text-[#00E59B]"
                    }`}
                  >
                    {ev.type}
                  </span>
                  <span className="text-[#F5F5F5]/85 text-[11px]">{JSON.stringify(ev.detail)}</span>
                </div>
                <span className="font-mono text-[10px] text-[#858585] shrink-0">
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

function FlowStage({
  step,
  detail,
  accent,
}: {
  step: string;
  detail: string;
  accent: string;
}) {
  return (
    <div
      className="sl-surface-well p-3 border-l-2"
      style={{ borderLeftColor: accent }}
    >
      <div className="font-mono font-semibold text-[11px]" style={{ color: accent }}>
        {step}
      </div>
      <div className="text-[11px] text-[#858585] mt-1">{detail}</div>
    </div>
  );
}
