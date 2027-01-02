import React, { useState } from 'react';
import {
  Gauge,
  Flame,
  ShieldCheck,
  AlertTriangle,
  Clock,
  HelpCircle,
  ChevronUp,
  Car,
  Server,
  Zap,
  CheckCircle2
} from 'lucide-react';
import { EditorialSparkle } from './PerformanceEditorialAccents';

interface ErrorBudgetBurnWidgetProps {
  sloTargetPct?: number;
  avgLatencyMs?: number;
  latencyThresholdMs?: number;
  driftPenalty?: number;
  httpErrorRatePct?: number;
  activeServicesCount?: number;
}

export const ErrorBudgetBurnWidget: React.FC<ErrorBudgetBurnWidgetProps> = ({
  sloTargetPct = 99.9,
  avgLatencyMs = 0,
  latencyThresholdMs = 200.0,
  driftPenalty = 0,
  httpErrorRatePct = 0,
}) => {
  const [showExplain, setShowExplain] = useState(false);
  const [analogyTab, setAnalogyTab] = useState<'real_life' | 'sre_engineering'>('real_life');

  // Estimated SRE Error Budget Proxy: combines live HTTP error-rate budget consumption
  // (against 100 - sloTargetPct, e.g. 0.1% for 99.9% SLO) with P95 latency SLO & drift burn pressure.
  const allowedErrorPct = Math.max(0.01, 100 - sloTargetPct);
  const httpConsumptionRatio = Math.min(1.0, Math.max(0, httpErrorRatePct) / allowedErrorPct);
  const latencyConsumptionRatio = Math.min(1.0, Math.max(0, avgLatencyMs) / Math.max(1, latencyThresholdMs));
  const driftLatencyProxyRatio = Math.min(1.0, latencyConsumptionRatio * 0.2 + Math.max(0, driftPenalty) * 0.8);
  const effectiveConsumptionRatio = Math.max(httpConsumptionRatio, driftLatencyProxyRatio);

  const remainingBudgetPct = Math.max(0, Math.min(100, (1.0 - effectiveConsumptionRatio) * 100));
  const httpBurnRate = httpErrorRatePct > 0 ? httpErrorRatePct / (allowedErrorPct * 0.25) : 0;
  const proxyBurnRate = 1.0 + Math.max(0, driftPenalty) * 6.0 + (latencyConsumptionRatio > 0.6 ? 2.5 : 0);
  const burnRate = Number(Math.max(0.6, httpBurnRate, proxyBurnRate).toFixed(2));
  const estimatedDaysRemaining = burnRate > 0 ? Math.max(1, Math.round(30.0 / burnRate)) : 30;

  const isSevereBurn = burnRate >= 4.0 || remainingBudgetPct < 40;
  const isElevatedBurn = (burnRate >= 2.0 || remainingBudgetPct < 70) && !isSevereBurn;

  // Convert SLO availability target (e.g. 99.9% -> 43.2 min/month) into consumed vs remaining minutes
  const totalMonthMinutes = 43200;
  const allowedDowntimeMinutes = ((100 - sloTargetPct) / 100) * totalMonthMinutes;
  const consumedMinutes = (allowedDowntimeMinutes * ((100 - remainingBudgetPct) / 100)).toFixed(1);
  const remainingMinutes = (allowedDowntimeMinutes * (remainingBudgetPct / 100)).toFixed(1);

  const getStatusBadge = () => {
    if (isSevereBurn) {
      return {
        label: 'Fast Burn Rate (Exhaustion Imminent)',
        color: 'border-rose-500/35 bg-rose-500/12 text-rose-300',
        icon: <Flame className="h-3.5 w-3.5 text-rose-400" />
      };
    }
    if (isElevatedBurn) {
      return {
        label: 'Elevated Drift Burn',
        color: 'border-amber-500/35 bg-amber-500/12 text-amber-300',
        icon: <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
      };
    }
    return {
      label: 'Nominal Burn (Sustainable)',
      color: 'border-emerald-500/35 bg-emerald-500/12 text-emerald-300',
      icon: <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
    };
  };

  const status = getStatusBadge();

  return (
    <div className="perf-card p-6 sm:p-8 space-y-6">
      {/* Top Header Row */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="perf-eyebrow">SRE Governance · Estimated Proxy</span>
            <EditorialSparkle className="h-3.5 w-3.5" />
          </div>
          <h3 className="text-xl font-medium tracking-tight text-zinc-100 flex items-center gap-2.5">
            <Gauge className="h-5 w-5 text-emerald-400" />
            <span>
              Error Budget &amp;{' '}
              <span className="font-serif-editorial font-semibold text-emerald-400">Burn Rate</span> Forecaster
            </span>
          </h3>
          <p className="text-xs text-zinc-400">
            Estimated budget proxy derived from live HTTP error rate ({httpErrorRatePct.toFixed(2)}%), P95 latency vs. {Math.round(latencyThresholdMs)}ms SLO, and historical drift pressure.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => setShowExplain(!showExplain)}
            className={`inline-flex items-center gap-1.5 rounded-full border px-4 py-1.5 font-mono text-xs font-semibold transition-all ${
              showExplain
                ? 'border-[#F5C451] bg-[#F5C451] text-[#090B0F]'
                : 'border-sky-500/35 bg-sky-500/10 text-sky-300 hover:bg-sky-500/20'
            }`}
            title="Click to view simple real-world analogy and SRE explanation"
          >
            {showExplain ? (
              <>
                <ChevronUp className="h-3.5 w-3.5" />
                Hide Scenario
              </>
            ) : (
              <>
                <HelpCircle className="h-3.5 w-3.5" />
                Explain with Scenario
              </>
            )}
          </button>

          <span className={`inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1 font-mono text-[11px] font-semibold ${status.color}`}>
            {status.icon}
            {status.label}
          </span>
        </div>
      </div>

      {/* 3 Spacious Metric Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-5 font-mono text-xs">
        <div className="perf-inner-tile p-5 space-y-3">
          <div className="text-[11px] uppercase tracking-wider text-zinc-500 flex justify-between">
            <span>Remaining Budget</span>
            <span className="text-emerald-400">{sloTargetPct}% SLO</span>
          </div>
          <div className="text-3xl font-bold text-zinc-100 tracking-tight">
            {remainingBudgetPct.toFixed(1)}%
          </div>
          <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
            <div
              className={`h-full rounded-full transition-all duration-500 ${
                remainingBudgetPct > 70 ? 'bg-emerald-400' : remainingBudgetPct > 40 ? 'bg-amber-400' : 'bg-rose-400'
              }`}
              style={{ width: `${remainingBudgetPct}%` }}
            />
          </div>
          <div className="text-[11px] text-zinc-400 font-sans">
            Safety margin: <strong className="text-zinc-200 font-mono">{remainingMinutes} mins</strong> left of {allowedDowntimeMinutes.toFixed(1)} mins
          </div>
        </div>

        <div className="perf-inner-tile p-5 space-y-3">
          <div className="text-[11px] uppercase tracking-wider text-zinc-500 flex justify-between">
            <span>Current Burn Rate</span>
            <span>Baseline: 1.0x</span>
          </div>
          <div className={`text-3xl font-bold tracking-tight ${
            isSevereBurn ? 'text-rose-400' : isElevatedBurn ? 'text-amber-400' : 'text-emerald-400'
          }`}>
            {burnRate}x
          </div>
          <p className="text-xs text-zinc-400 font-sans leading-relaxed">
            {burnRate <= 1.2
              ? 'Sustainable 30-day budget consumption'
              : `Consuming safety budget ${burnRate}x faster than expected.`}
          </p>
        </div>

        <div className="perf-inner-tile p-5 space-y-3">
          <div className="text-[11px] uppercase tracking-wider text-zinc-500 flex justify-between">
            <span>Depletion Forecast</span>
            <Clock className="h-3.5 w-3.5 text-[#60A5FA]" />
          </div>
          <div className="text-3xl font-bold text-[#60A5FA] tracking-tight">
            ~{estimatedDaysRemaining} {estimatedDaysRemaining === 1 ? 'Day' : 'Days'}
          </div>
          <p className="text-xs text-zinc-400 font-sans leading-relaxed">
            {estimatedDaysRemaining > 14 ? 'Safe — free to deploy new features' : 'Caution — deploy freeze recommended'}
          </p>
        </div>
      </div>

      {/* Expandable Intuitive Explanation Section */}
      {showExplain && (
        <div className="rounded-[20px] border border-[#60A5FA]/25 bg-[#0D1320] p-6 space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.07] pb-5">
            <div className="space-y-1">
              <h4 className="text-sm font-semibold text-[#60A5FA] flex items-center gap-2">
                <HelpCircle className="h-4 w-4" /> What Are Error Budget &amp; Burn Rate?
              </h4>
              <p className="text-xs text-zinc-400 leading-relaxed">
                Understand Google SRE methodology through a real-world vehicle analogy and cloud microservices.
              </p>
            </div>

            <div className="flex items-center gap-1.5 rounded-full border border-white/[0.1] bg-[#090B0F] p-1 font-mono text-xs">
              <button
                type="button"
                onClick={() => setAnalogyTab('real_life')}
                className={`rounded-full px-3.5 py-1.5 transition-colors flex items-center gap-1.5 ${
                  analogyTab === 'real_life'
                    ? 'bg-[#2563EB] text-white font-semibold'
                    : 'text-zinc-400 hover:text-zinc-100'
                }`}
              >
                <Car className="h-3.5 w-3.5" /> Fuel Tank Analogy
              </button>
              <button
                type="button"
                onClick={() => setAnalogyTab('sre_engineering')}
                className={`rounded-full px-3.5 py-1.5 transition-colors flex items-center gap-1.5 ${
                  analogyTab === 'sre_engineering'
                    ? 'bg-[#2563EB] text-white font-semibold'
                    : 'text-zinc-400 hover:text-zinc-100'
                }`}
              >
                <Server className="h-3.5 w-3.5" /> Microservices &amp; SRE
              </button>
            </div>
          </div>

          {analogyTab === 'real_life' ? (
            <div className="space-y-5">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div className="perf-inner-tile p-5 space-y-2.5">
                  <div className="flex items-center gap-2 text-xs font-semibold text-emerald-400">
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-500/15 text-[11px]">1</span>
                    Error Budget = Monthly Fuel Tank
                  </div>
                  <p className="text-xs text-zinc-400 leading-relaxed">
                    Imagine a <strong className="text-zinc-200">30-liter fuel tank</strong> for 30 days.
                    Consuming a steady <strong className="text-zinc-200">1 liter/day</strong> keeps you safely on the road all month.
                  </p>
                  <div className="font-mono text-[11px] text-emerald-300 bg-emerald-500/10 rounded-full px-3 py-1 inline-block">
                    Burn Rate = 1.0x (Optimal)
                  </div>
                </div>

                <div className="perf-inner-tile border-amber-500/20 p-5 space-y-2.5">
                  <div className="flex items-center gap-2 text-xs font-semibold text-amber-400">
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-amber-500/15 text-[11px]">2</span>
                    Burn Rate = Consumption Speed
                  </div>
                  <p className="text-xs text-zinc-400 leading-relaxed">
                    With a fuel leak, you suddenly burn <strong className="text-zinc-200">4.5 liters in a day</strong> — consuming supply <strong className="text-zinc-200">4.5x faster</strong> than planned.
                  </p>
                  <div className="font-mono text-[11px] text-amber-300 bg-amber-500/10 rounded-full px-3 py-1 inline-block">
                    Burn Rate = 4.5x (Fast Burn)
                  </div>
                </div>

                <div className="perf-inner-tile border-rose-500/20 p-5 space-y-2.5">
                  <div className="flex items-center gap-2 text-xs font-semibold text-rose-400">
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-rose-500/15 text-[11px]">3</span>
                    Depletion = Day You Run Dry
                  </div>
                  <p className="text-xs text-zinc-400 leading-relaxed">
                    At 4.5 liters/day, your 30-day supply runs dry in <strong className="text-zinc-200">~6.6 days</strong>. Fix the leak before stalling.
                  </p>
                  <div className="font-mono text-[11px] text-rose-300 bg-rose-500/10 rounded-full px-3 py-1 inline-block">
                    30 / 4.5 = ~6.6 Days
                  </div>
                </div>
              </div>

              <div className="rounded-2xl border border-sky-500/25 bg-sky-500/[0.06] p-4 flex items-start gap-3 text-xs text-sky-200">
                <CheckCircle2 className="h-4 w-4 text-sky-400 shrink-0 mt-0.5" />
                <div className="space-y-1">
                  <strong className="text-zinc-100">How This Applies to Microservices</strong>
                  <p className="text-xs text-zinc-400 leading-relaxed">
                    An <strong className="text-zinc-200">Error Budget</strong> is the maximum permissible downtime or latency breach in a 30-day window (99.9% SLO = 43.2 mins). Slow queries or memory leaks burn through this margin rapidly.
                  </p>
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-5">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="perf-inner-tile p-5 space-y-3">
                  <div className="text-xs font-semibold text-zinc-100 flex items-center gap-2">
                    <Zap className="h-3.5 w-3.5 text-[#F5C451]" /> Quantitative Breakdown (99.9% SLO)
                  </div>
                  <div className="space-y-2 font-mono text-xs text-zinc-400">
                    <div className="flex justify-between border-b border-white/[0.06] pb-2">
                      <span>Estimation Model</span>
                      <strong className="text-sky-300">HTTP SLI + Latency/Drift Proxy</strong>
                    </div>
                    <div className="flex justify-between border-b border-white/[0.06] pb-2">
                      <span>Month Window</span>
                      <strong className="text-zinc-100">43,200 Mins</strong>
                    </div>
                    <div className="flex justify-between border-b border-white/[0.06] pb-2">
                      <span>99.9% Allowed Downtime</span>
                      <strong className="text-emerald-400">43.2 Mins (0.1%)</strong>
                    </div>
                    <div className="flex justify-between border-b border-white/[0.06] pb-2">
                      <span>Consumed Downtime</span>
                      <strong className="text-amber-400">{consumedMinutes} Mins ({(100 - remainingBudgetPct).toFixed(1)}%)</strong>
                    </div>
                    <div className="flex justify-between pt-1">
                      <span>Remaining Margin</span>
                      <strong className="text-[#60A5FA]">{remainingMinutes} Mins ({remainingBudgetPct.toFixed(1)}%)</strong>
                    </div>
                  </div>
                </div>

                <div className="perf-inner-tile p-5 space-y-3">
                  <div className="text-xs font-semibold text-zinc-100 flex items-center gap-2">
                    <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" /> Engineering Governance Rules
                  </div>
                  <div className="space-y-2.5 text-xs text-zinc-400 leading-relaxed">
                    <div className="flex items-start gap-2.5">
                      <span className="font-mono text-emerald-400 font-semibold shrink-0">1.0x–1.5x</span>
                      <span><strong className="text-zinc-200">Safe to Ship:</strong> Developers can freely deploy releases and schema updates.</span>
                    </div>
                    <div className="flex items-start gap-2.5">
                      <span className="font-mono text-amber-400 font-semibold shrink-0">2.0x–3.5x</span>
                      <span><strong className="text-zinc-200">Warning Alert:</strong> Latency drift or N+1 queries detected; prioritize optimization.</span>
                    </div>
                    <div className="flex items-start gap-2.5">
                      <span className="font-mono text-rose-400 font-semibold shrink-0">&ge; 4.0x</span>
                      <span><strong className="text-zinc-200">Feature Freeze:</strong> Halt non-critical deploys until reliability hotfixes land.</span>
                    </div>
                  </div>
                </div>
              </div>

              <div className="perf-inner-tile p-5 space-y-3 font-mono text-xs">
                <div className="perf-eyebrow">Google SRE Multi-Window Alert Thresholds</div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div className="rounded-xl border border-rose-500/25 bg-rose-500/[0.06] p-3.5 space-y-1">
                    <div className="font-semibold text-rose-400 flex items-center gap-1.5">
                      <Flame className="h-3.5 w-3.5" /> 1-Hour Window
                    </div>
                    <div className="text-zinc-200">Burn Rate &gt; 14.4x</div>
                    <div className="text-[11px] font-sans text-rose-300/80">Page on-call engineer</div>
                  </div>
                  <div className="rounded-xl border border-amber-500/25 bg-amber-500/[0.06] p-3.5 space-y-1">
                    <div className="font-semibold text-amber-400 flex items-center gap-1.5">
                      <AlertTriangle className="h-3.5 w-3.5" /> 6-Hour Window
                    </div>
                    <div className="text-zinc-200">Burn Rate &gt; 6.0x</div>
                    <div className="text-[11px] font-sans text-amber-300/80">High priority ticket (5% in 6h)</div>
                  </div>
                  <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/[0.06] p-3.5 space-y-1">
                    <div className="font-semibold text-emerald-400 flex items-center gap-1.5">
                      <CheckCircle2 className="h-3.5 w-3.5" /> 3-Day Window
                    </div>
                    <div className="text-zinc-200">Burn Rate &gt; 1.0x</div>
                    <div className="text-[11px] font-sans text-emerald-300/80">Weekly sprint review</div>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
