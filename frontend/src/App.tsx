import React, { useState } from "react";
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
  ShieldCheck,
  Wrench,
} from "lucide-react";
import { useSentinelData } from "./hooks/useSentinelData";
import { AIIntelligence } from "./pages/AIIntelligence";
import { CommandCenter } from "./pages/CommandCenter";
import { IncidentManagement } from "./pages/IncidentManagement";
import { InfrastructurePage } from "./pages/InfrastructurePage";
import { OperationalMemory } from "./pages/OperationalMemory";
import { PerformanceAnalytics } from "./pages/PerformanceAnalytics";
import { RecoveryCenter } from "./pages/RecoveryCenter";
import { SettingsPage } from "./pages/SettingsPage";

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
  const data = useSentinelData(2000);

  const pendingApprovals = data.incidents.filter((i) => i.state === "AWAITING_APPROVAL").length;

  return (
    <div className="min-h-screen bg-[#060b14] text-slate-100 flex flex-col lg:flex-row">
      {/* Sidebar */}
      <aside className="w-full lg:w-64 shrink-0 bg-[#0b1220] border-b lg:border-b-0 lg:border-r border-slate-800/90 flex flex-col">
        <div className="px-5 py-4 border-b border-slate-800 flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-cyan-500/15 border border-cyan-500/40 flex items-center justify-center text-cyan-400">
            <ShieldCheck className="w-5 h-5" />
          </div>
          <div>
            <div className="font-bold tracking-tight text-slate-100 leading-tight">
              SentinelLoop
            </div>
            <div className="text-[10px] uppercase tracking-wider text-cyan-400/90">
              Memory-Adaptive Ops
            </div>
          </div>
        </div>

        <nav className="p-3 flex lg:flex-col gap-1 overflow-x-auto lg:overflow-visible">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className={`flex items-center justify-between gap-2 px-3 py-2.5 rounded-lg text-xs font-medium whitespace-nowrap transition-colors ${
                  active
                    ? "bg-cyan-500/15 text-cyan-300 border border-cyan-500/30"
                    : "text-slate-400 hover:text-slate-100 hover:bg-slate-800/50 border border-transparent"
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="w-4 h-4 shrink-0" />
                  {item.label}
                </span>
                {item.id === "recovery" && pendingApprovals > 0 && (
                  <span className="px-1.5 py-0.5 rounded-full text-[10px] bg-amber-500/20 text-amber-300 font-bold">
                    {pendingApprovals}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="hidden lg:block mt-auto p-4 border-t border-slate-800 text-[11px] text-slate-500 space-y-1">
          <div className="flex items-center justify-between">
            <span>Controller API</span>
            <span className={data.connected ? "text-emerald-400" : "text-rose-400"}>
              {data.connected ? "Connected" : "Offline"}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span>Mode</span>
            <span className="font-mono text-slate-300">
              {data.settings?.benchmark_mode || "memory_adaptive"}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span>Poll Interval</span>
            <span className="font-mono text-slate-300">2.0s</span>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="px-6 py-3.5 bg-[#0b1220]/70 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Activity className="w-4 h-4 text-cyan-400" />
            <h1 className="text-sm font-semibold text-slate-100">
              {NAV_ITEMS.find((n) => n.id === activeTab)?.label}
            </h1>
          </div>

          <div className="flex items-center gap-3 text-xs">
            {data.error && (
              <span className="text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded px-2.5 py-1">
                {data.error}
              </span>
            )}
            <span className="text-slate-400 font-mono text-[11px]">
              {data.lastUpdated ? `Synced ${data.lastUpdated.slice(11, 19)}Z` : "Connecting..."}
            </span>
            <button
              type="button"
              onClick={() => void data.refresh()}
              className="p-1.5 rounded-lg bg-slate-900 border border-slate-700 text-slate-300 hover:text-cyan-300"
              title="Refresh now"
            >
              <RefreshCw className="w-3.5 h-3.5" />
            </button>
          </div>
        </header>

        <main className="flex-1 p-6 overflow-y-auto">
          {activeTab === "command" && (
            <CommandCenter
              services={data.services}
              incidents={data.incidents}
              selectedDetail={data.selectedDetail}
              stats={data.stats}
              events={data.events}
              onRefresh={() => void data.refresh()}
              onNavigate={setActiveTab}
            />
          )}
          {activeTab === "infrastructure" && (
            <InfrastructurePage services={data.services} incidents={data.incidents} />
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
            <OperationalMemory memory={data.memory} events={data.events} />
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
              onRefresh={() => void data.refresh()}
            />
          )}
          {activeTab === "settings" && (
            <SettingsPage settings={data.settings} onRefresh={() => void data.refresh()} />
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
