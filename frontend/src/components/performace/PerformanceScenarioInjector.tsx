import React, { useState } from 'react';
import {
  Zap,
  Flame,
  ShieldAlert,
  RotateCcw,
  CheckCircle2,
  Activity,
  AlertTriangle,
  Loader2
} from 'lucide-react';
import { EditorialSparkle } from './PerformanceEditorialAccents';

export type PerformanceScenarioId = 'LIVE' | 'NOMINAL' | 'SEQUENTIAL_N_PLUS_1' | 'POD_WARMUP' | 'TRAFFIC_SPIKE';

export interface ScenarioDefinition {
  id: PerformanceScenarioId;
  label: string;
  badge: string;
  badgeColor: string;
  description: string;
  icon: React.ReactNode;
}

export const SCENARIOS: ScenarioDefinition[] = [
  {
    id: 'LIVE',
    label: 'Live Scraped Cluster',
    badge: 'Real-Time Telemetry',
    badgeColor: 'border-white/15 bg-white/5 text-zinc-200',
    description: 'Scrapes live metrics from active Prometheus (:9090), Jaeger (:16686), and Docker containers.',
    icon: <RotateCcw className="h-3.5 w-3.5 text-zinc-400" />
  },
  {
    id: 'NOMINAL',
    label: 'Scenario A: Nominal Optimal Flow',
    badge: 'Optimal · Level 4',
    badgeColor: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300',
    description: 'Concurrent Promise.all calls, sub-25ms latency, Apdex 0.995, healthy RAM cgroups (P-Score ~91.5).',
    icon: <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
  },
  {
    id: 'SEQUENTIAL_N_PLUS_1',
    label: 'Scenario B: Sequential N+1 DB Bottleneck',
    badge: 'Degraded · Level 2',
    badgeColor: 'border-amber-500/35 bg-amber-500/10 text-amber-300',
    description: 'Downstream blocking loops on order-service-1; latency drifts to 68ms, tail ratio spikes to 2.4x (P-Score ~63.8).',
    icon: <Flame className="h-3.5 w-3.5 text-amber-400" />
  },
  {
    id: 'POD_WARMUP',
    label: 'Scenario C: Pod Startup & 90s Grace Filter',
    badge: 'Noise Suppressed · Level 3',
    badgeColor: 'border-sky-500/35 bg-sky-500/10 text-sky-300',
    description: 'Pod uptime 45s (<90s) experiencing CPU initialization spike; 90s filter suppresses false alarm to 0 pts!',
    icon: <ShieldAlert className="h-3.5 w-3.5 text-sky-400" />
  },
  {
    id: 'TRAFFIC_SPIKE',
    label: 'Scenario D: 200 VU Traffic Spike Burst',
    badge: 'Outlier Anomaly · Level 1',
    badgeColor: 'border-rose-500/35 bg-rose-500/10 text-rose-300',
    description: 'Sudden 200 VU concurrent burst; CPU reaches 94%, P95 latency spikes to 180ms, triggering ML outlier alert (P-Score ~38.2).',
    icon: <AlertTriangle className="h-3.5 w-3.5 text-rose-400" />
  }
];

interface PerformanceScenarioInjectorProps {
  activeScenario: PerformanceScenarioId;
  onSelectScenario: (scenarioId: PerformanceScenarioId) => void;
  onRefreshLive?: () => void;
}

export const PerformanceScenarioInjector: React.FC<PerformanceScenarioInjectorProps> = ({
  activeScenario,
  onSelectScenario,
  onRefreshLive,
}) => {
  const currentScenarioDef = SCENARIOS.find((s) => s.id === activeScenario) || SCENARIOS[0];
  const [isTriggering, setIsTriggering] = useState<boolean>(false);
  const [triggerStatus, setTriggerStatus] = useState<string | null>(null);

  // Injects a synthetic telemetry profile into the FastAPI Performance Engine (:8000)
  // so Isolation Forest detection, 90s cold-start filtering, and P-Score updates can be demonstrated live.
  const handleTriggerBackendLoad = async (mode: 'spike' | 'startup' | 'normal') => {
    setIsTriggering(true);
    setTriggerStatus(`Injecting ${mode.toUpperCase()} profile into FastAPI Engine...`);
    const nextScenario: PerformanceScenarioId =
      mode === 'spike' ? 'TRAFFIC_SPIKE' : mode === 'startup' ? 'POD_WARMUP' : 'LIVE';

    try {
      const res = await fetch(`/api/anomaly/loadtest/trigger?mode=${mode}`, { method: 'POST' });
      if (res.ok) {
        setTriggerStatus(`${mode.toUpperCase()} profile injected on :8000 — refreshing live evaluation.`);
        onSelectScenario('LIVE');
        if (onRefreshLive) {
          setTimeout(onRefreshLive, 300);
        }
      } else {
        setTriggerStatus(`Backend unavailable — local simulation active (${mode})`);
        onSelectScenario(nextScenario);
      }
    } catch {
      setTriggerStatus(`Backend unavailable — simulated locally: ${mode}`);
      onSelectScenario(nextScenario);
    } finally {
      setIsTriggering(false);
      setTimeout(() => setTriggerStatus(null), 4000);
    }
  };

  return (
    <div className="perf-shell p-6 sm:p-8 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[#2563EB]/15 border border-[#60A5FA]/35 px-3 py-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-[#60A5FA]">
              <Zap className="h-3 w-3" /> Demo Sandbox
            </span>
            <EditorialSparkle className="h-4 w-4" />
          </div>
          <h3 className="text-lg font-medium tracking-tight text-zinc-100">
            Live Stress &amp; Bottleneck{' '}
            <span className="font-serif-editorial font-semibold text-[#60A5FA]">Scenario Injector</span>
          </h3>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {triggerStatus && (
            <span className="rounded-full border border-[#F5C451]/35 bg-[#F5C451]/10 px-3.5 py-1 font-mono text-[11px] font-medium text-[#F5C451]">
              {triggerStatus}
            </span>
          )}
          <span className="rounded-full border border-white/[0.09] bg-white/[0.03] px-3.5 py-1 font-mono text-xs text-zinc-400">
            Active: <strong className="text-zinc-100">{currentScenarioDef.label.split(':')[0]}</strong>
          </span>
        </div>
      </div>

      {/* Scenario Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
        {SCENARIOS.map((sc) => {
          const isActive = activeScenario === sc.id;
          return (
            <button
              key={sc.id}
              type="button"
              onClick={() => onSelectScenario(sc.id)}
              className={`rounded-[18px] border p-4 text-left transition-all duration-200 flex flex-col justify-between gap-3 ${
                isActive
                  ? 'border-[#60A5FA]/50 bg-[#162033] ring-1 ring-[#60A5FA]/30 shadow-[0_12px_30px_-14px_rgba(37,99,235,0.45)]'
                  : 'border-white/[0.08] bg-[#131824]/90 hover:border-white/[0.18] hover:-translate-y-0.5'
              }`}
            >
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-zinc-100 flex items-center gap-1.5 truncate">
                    {sc.icon}
                    {sc.id === 'LIVE' ? 'Live Telemetry' : sc.label.split(':')[0]}
                  </span>
                </div>
                <span className={`inline-block rounded-full px-2.5 py-0.5 font-mono text-[10px] font-semibold border ${sc.badgeColor}`}>
                  {sc.badge.split(' · ')[0]}
                </span>
              </div>
              <p className="text-[11px] text-zinc-400 line-clamp-3 leading-relaxed">
                {sc.description}
              </p>
            </button>
          );
        })}
      </div>

      {/* Direct Live Cluster Traffic Injector Controls */}
      <div className="flex flex-wrap items-center justify-between gap-4 pt-5 border-t border-white/[0.07] text-xs">
        <span className="text-zinc-400 font-mono text-xs flex items-center gap-2">
          <Activity className="h-4 w-4 text-[#60A5FA]" />
          Live Cluster Traffic Generator (Port 8000 &amp; 8787)
        </span>
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            disabled={isTriggering}
            onClick={() => handleTriggerBackendLoad('spike')}
            className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/35 bg-rose-500/10 hover:bg-rose-500/20 px-4 py-1.5 text-xs font-medium text-rose-300 transition-all"
            title="Injects 200 VU extreme load to trigger Isolation Forest ML anomaly"
          >
            {isTriggering ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <AlertTriangle className="h-3.5 w-3.5 text-rose-400" />}
            Inject 200 VU Traffic Spike
          </button>

          <button
            type="button"
            disabled={isTriggering}
            onClick={() => handleTriggerBackendLoad('startup')}
            className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/35 bg-sky-500/10 hover:bg-sky-500/20 px-4 py-1.5 text-xs font-medium text-sky-300 transition-all"
            title="Simulates pod cold-start (<90s) demonstrating false-positive noise suppression"
          >
            <ShieldAlert className="h-3.5 w-3.5 text-sky-400" />
            Simulate Pod Startup (&lt;90s)
          </button>

          <button
            type="button"
            disabled={isTriggering}
            onClick={() => handleTriggerBackendLoad('normal')}
            className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/10 hover:bg-emerald-500/20 px-4 py-1.5 text-xs font-medium text-emerald-300 transition-all"
            title="Restores nominal baseline operational bounds"
          >
            <RotateCcw className="h-3.5 w-3.5 text-emerald-400" />
            Restore Normal Baseline
          </button>
        </div>
      </div>
    </div>
  );
};
