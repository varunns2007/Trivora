import React, { Suspense, lazy, useState } from "react";
import { MotionConfig } from "framer-motion";
import {
  Activity,
  BarChart3,
  Brain,
  Database,
  Flame,
  LayoutDashboard,
  Network,
  RefreshCw,
  Settings,
  Wrench,
} from "lucide-react";
import { SentinelLoopLogo } from "./components/BrandLogos";
import { useSentinelData } from "./hooks/useSentinelData";
import { CommandCenter } from "./pages/CommandCenter";

const InfrastructurePage = lazy(() =>
  import("./pages/InfrastructurePage").then((m) => ({ default: m.InfrastructurePage }))
);
const IncidentManagement = lazy(() =>
  import("./pages/IncidentManagement").then((m) => ({ default: m.IncidentManagement }))
);
const AIIntelligence = lazy(() =>
  import("./pages/AIIntelligence").then((m) => ({ default: m.AIIntelligence }))
);
const OperationalMemory = lazy(() =>
  import("./pages/OperationalMemory").then((m) => ({ default: m.OperationalMemory }))
);
const RecoveryCenter = lazy(() =>
  import("./pages/RecoveryCenter").then((m) => ({ default: m.RecoveryCenter }))
);
const PerformanceAnalytics = lazy(() =>
  import("./pages/PerformanceAnalytics").then((m) => ({ default: m.PerformanceAnalytics }))
);
const SettingsPage = lazy(() =>
  import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage }))
);

const NAV_ITEMS = [
  { id: "command", label: "Command Center", icon: LayoutDashboard },
  { id: "infrastructure", label: "Infrastructure", icon: Network },
  { id: "incidents", label: "Incident Management", icon: Flame },
  { id: "intelligence", label: "AI Intelligence", icon: Brain },
  { id: "memory", label: "Operational Memory", icon: Database },
  { id: "recovery", label: "Recovery Center", icon: Wrench },
  { id: "analytics", label: "Performance Analytics", icon: BarChart3 },
  { id: "settings", label: "Settings", icon: Settings },
];

export function App() {
  const [activeTab, setActiveTab] = useState("command");
  const data = useSentinelData(1000);

  const pendingApprovals = data.incidents.filter((i) => i.state === "AWAITING_APPROVAL").length;
  const activeCount = data.stats?.active_incidents ?? 0;

  return (
    <MotionConfig reducedMotion="user">
      <div className="min-h-screen bg-black text-[#F5F5F5] flex flex-col lg:flex-row">
        {/* Sidebar */}
        <aside className="w-full lg:w-64 shrink-0 bg-[#050505] border-b lg:border-b-0 lg:border-r border-[#202020] flex flex-col">
          <div className="px-5 py-4 border-b border-[#202020] flex items-center gap-3">
            <div className="w-9 h-9 rounded-lg bg-[#090909] border border-[#202020] flex items-center justify-center shadow-[0_0_20px_rgba(0,217,255,0.08)]">
              <SentinelLoopLogo className="w-5 h-5" />
            </div>
            <div>
              <div className="font-semibold tracking-tight text-[#F5F5F5] leading-tight text-sm">
                SentinelLoop
              </div>
              <div className="text-[10px] uppercase tracking-widest font-mono text-[#00D9FF]">
                Autonomous Ops
              </div>
            </div>
          </div>

          <nav className="p-2.5 flex lg:flex-col gap-1 overflow-x-auto lg:overflow-visible">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveTab(item.id)}
                  className={`flex items-center justify-between gap-2 px-3 py-2 rounded-lg text-xs font-medium whitespace-nowrap transition-colors ${
                    active
                      ? "bg-[#101010] text-[#F5F5F5] border border-[#262626] shadow-[inset_2px_0_0_0_#00D9FF]"
                      : "text-[#858585] hover:text-[#F5F5F5] hover:bg-[#090909] border border-transparent"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon
                      className={`w-4 h-4 shrink-0 ${
                        active ? "text-[#00D9FF]" : "text-[#858585]"
                      }`}
                    />
                    {item.label}
                  </span>
                  {item.id === "recovery" && pendingApprovals > 0 && (
                    <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[#FFB020]/15 text-[#FFB020] border border-[#FFB020]/30 font-semibold">
                      {pendingApprovals}
                    </span>
                  )}
                  {item.id === "incidents" && activeCount > 0 && (
                    <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[#FF4057]/15 text-[#FF4057] border border-[#FF4057]/30 font-semibold">
                      {activeCount}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          <div className="hidden lg:block mt-auto p-4 border-t border-[#202020] text-[11px] text-[#858585] space-y-2">
            <div className="flex items-center justify-between">
              <span>Controller API</span>
              <span className="inline-flex items-center gap-1.5 font-mono">
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    data.connected ? "bg-[#00E59B]" : "bg-[#FF4057]"
                  }`}
                />
                <span className={data.connected ? "text-[#00E59B]" : "text-[#FF4057]"}>
                  {data.connected ? "ONLINE" : "OFFLINE"}
                </span>
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span>Routing Mode</span>
              <span className="font-mono text-[#F5F5F5]">
                {data.settings?.benchmark_mode || "memory_adaptive"}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span>Poll Cadence</span>
              <span className="font-mono text-[#00D9FF]">
                {(data.effectivePollMs / 1000).toFixed(2)}s
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span>L1 / L3 Entries</span>
              <span className="font-mono text-[#F5F5F5]">
                {data.memory?.l1_entries?.length ?? 0} / {data.memory?.l3_entries?.length ?? 0}
              </span>
            </div>
          </div>
        </aside>

        {/* Main Content */}
        <div className="flex-1 min-w-0 flex flex-col bg-black">
          <header className="px-6 py-3 bg-[#050505]/95 border-b border-[#202020] flex flex-wrap items-center justify-between gap-3 sticky top-0 z-20 backdrop-blur-sm">
            <div className="flex items-center gap-3">
              <Activity className="w-4 h-4 text-[#00D9FF]" />
              <h1 className="text-sm font-semibold text-[#F5F5F5] tracking-tight">
                {NAV_ITEMS.find((n) => n.id === activeTab)?.label}
              </h1>
              <span className="hidden sm:inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-[#090909] border border-[#202020] text-[10px] font-mono text-[#858585]">
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    (data.stats?.unhealthy_services ?? 0) === 0
                      ? "bg-[#00E59B]"
                      : "bg-[#FF4057] animate-pulse"
                  }`}
                />
                {data.stats?.healthy_services ?? 0}/{data.services.length || 3} HEALTHY
              </span>
            </div>

            <div className="flex items-center gap-3 text-xs">
              {data.error && (
                <span className="text-[#FF4057] bg-[#FF4057]/10 border border-[#FF4057]/30 rounded px-2.5 py-1 font-mono text-[11px]">
                  {data.error}
                </span>
              )}
              <span className="text-[#858585] font-mono text-[11px]">
                {data.lastUpdated ? `SYNC ${data.lastUpdated.slice(11, 19)}Z` : "CONNECTING..."}
              </span>
              <button
                type="button"
                onClick={() => void data.refresh()}
                className="p-1.5 rounded-lg bg-[#090909] border border-[#202020] text-[#858585] hover:text-[#00D9FF] hover:border-[#333333] transition-colors"
                title="Refresh telemetry"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            </div>
          </header>

          <main className="flex-1 p-5 lg:p-6 overflow-y-auto">
            <Suspense
              fallback={
                <div className="sl-card p-10 text-center text-xs font-mono text-[#858585]">
                  Loading observability workspace...
                </div>
              }
            >
              {activeTab === "command" && (
                <CommandCenter
                  services={data.services}
                  telemetryHistory={data.telemetryHistory}
                  kpiHistory={data.kpiHistory}
                  incidents={data.incidents}
                  selectedDetail={data.selectedDetail}
                  stats={data.stats}
                  events={data.events}
                  onRefresh={() => void data.refresh()}
                  onNavigate={setActiveTab}
                />
              )}
              {activeTab === "infrastructure" && (
                <InfrastructurePage
                  services={data.services}
                  telemetryHistory={data.telemetryHistory}
                  incidents={data.incidents}
                  selectedDetail={data.selectedDetail}
                />
              )}
              {activeTab === "incidents" && (
                <IncidentManagement
                  incidents={data.incidents}
                  selectedId={data.selectedIncidentId}
                  detail={data.selectedDetail}
                  onSelect={data.selectIncident}
                />
              )}
              {activeTab === "intelligence" && (
                <AIIntelligence
                  models={data.models}
                  selectedDetail={data.selectedDetail}
                  onRefresh={() => void data.refresh()}
                />
              )}
              {activeTab === "memory" && (
                <OperationalMemory
                  memory={data.memory}
                  events={data.events}
                  incidents={data.incidents}
                />
              )}
              {activeTab === "recovery" && (
                <RecoveryCenter
                  incidents={data.incidents}
                  selectedDetail={data.selectedDetail}
                  onSelectIncident={data.selectIncident}
                  onRefresh={() => void data.refresh()}
                />
              )}
              {activeTab === "analytics" && (
                <PerformanceAnalytics
                  benchmarks={data.benchmarks}
                  stats={data.stats}
                  models={data.models}
                  onRefresh={() => void data.refresh()}
                />
              )}
              {activeTab === "settings" && (
                <SettingsPage
                  settings={data.settings}
                  models={data.models}
                  onRefresh={() => void data.refresh()}
                />
              )}
            </Suspense>
          </main>
        </div>
      </div>
    </MotionConfig>
  );
}

export default App;
