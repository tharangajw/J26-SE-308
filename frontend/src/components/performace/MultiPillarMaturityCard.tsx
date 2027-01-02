import React, { useState, useEffect, useCallback } from 'react';
import {
  Layers,
  Zap,
  ShieldCheck,
  Eye,
  GitBranch,
  RefreshCw
} from 'lucide-react';
import { EditorialSparkle, ShellBackdropArc } from './PerformanceEditorialAccents';

/**
 * Cross-pillar enterprise maturity summary card combining live Performance (35%),
 * Resilience (25%), Observability (25%), and CI/CD (15%) scores from /composite/multi-pillar.
 */
interface MultiPillarData {
  evaluationId: string;
  timestamp: string;
  serviceId: string;
  compositeMaturity: number | null;
  maturityTier: string;
  livePillarsCount?: number;
  totalPillarsCount?: number;
  offlinePillars?: string[];
  isPartialComposite?: boolean;
  pillarScores: {
    pScore: {
      score: number | null;
      performanceScore?: number | null;
      scalabilityScore?: number | null;
      opScore?: number | null;
      nominalWeight?: number;
      weight: number;
      weightedContribution: number;
      isLive: boolean;
      status?: string;
      source: string;
    };
    rScore: { score: number | null; nominalWeight?: number; weight: number; weightedContribution: number; isLive: boolean; status?: string; source: string };
    oScore: { score: number | null; nominalWeight?: number; weight: number; weightedContribution: number; isLive: boolean; status?: string; source: string };
    cScore: { score: number | null; rawRiskScore?: number | null; nominalWeight?: number; weight: number; weightedContribution: number; isLive: boolean; status?: string; source: string };
  };
}

interface MultiPillarMaturityCardProps {
  serviceId: string;
}

export const MultiPillarMaturityCard: React.FC<MultiPillarMaturityCardProps> = ({ serviceId }) => {
  const [data, setData] = useState<MultiPillarData | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);

  // Pulls weighted 4-pillar maturity scores from the Python performance engine proxy
  const fetchMultiPillar = useCallback(async () => {
    setIsRefreshing(true);
    try {
      const res = await fetch(
        `/api/anomaly/composite/multi-pillar?service_id=${encodeURIComponent(serviceId)}`
      );
      if (res.ok) {
        const payload: MultiPillarData = await res.json();
        setData(payload);
      }
    } catch (err) {
      console.warn('Failed to fetch multi-pillar maturity', err);
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, [serviceId]);

  useEffect(() => {
    fetchMultiPillar();
    const interval = setInterval(fetchMultiPillar, 60_000);
    return () => clearInterval(interval);
  }, [fetchMultiPillar]);

  if (isLoading && !data) {
    return (
      <div className="perf-card p-8 text-center text-sm text-zinc-400">
        Evaluating enterprise cross-pillar maturity...
      </div>
    );
  }

  const pPillar = data?.pillarScores?.pScore;
  const rPillar = data?.pillarScores?.rScore;
  const oPillar = data?.pillarScores?.oScore;
  const cPillar = data?.pillarScores?.cScore;

  const pScore = pPillar?.isLive && typeof pPillar.score === 'number' ? pPillar.score : null;
  const pComponentScore = pPillar?.performanceScore ?? null;
  const sComponentScore = pPillar?.scalabilityScore ?? null;
  const rScore = rPillar?.isLive && typeof rPillar.score === 'number' ? rPillar.score : null;
  const oScore = oPillar?.isLive && typeof oPillar.score === 'number' ? oPillar.score : null;
  const cScore = cPillar?.isLive && typeof cPillar.score === 'number' ? cPillar.score : null;
  const composite = typeof data?.compositeMaturity === 'number' ? data.compositeMaturity : null;
  const tier = data?.maturityTier ?? 'Unavailable (All Pillars Offline)';
  const liveCount = data?.livePillarsCount ?? [pScore, rScore, oScore, cScore].filter((v) => v !== null).length;
  const totalCount = data?.totalPillarsCount ?? 4;
  const isPartial = Boolean(data?.isPartialComposite || liveCount < totalCount);

  return (
    <div className="perf-shell p-6 sm:p-8 space-y-7">
      <ShellBackdropArc />

      <div className="relative z-10 flex flex-wrap items-start justify-between gap-5">
        <div className="space-y-2 max-w-2xl">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="perf-eyebrow">Cross-Pillar Synthesis</span>
            <span className="rounded-full bg-emerald-500/12 border border-emerald-500/30 px-3 py-0.5 font-mono text-[10px] font-semibold text-emerald-300">
              {tier}
            </span>
            {isPartial && (
              <span className="rounded-full bg-amber-500/12 border border-amber-500/30 px-3 py-0.5 font-mono text-[10px] font-semibold text-amber-300">
                {liveCount}/{totalCount} Live Pillars (Renormalized)
              </span>
            )}
          </div>
          <h3 className="text-xl sm:text-2xl font-medium tracking-tight text-zinc-100 flex items-center gap-2.5">
            <Layers className="h-5 w-5 text-[#60A5FA]" />
            <span>
              Unified Enterprise{' '}
              <span className="font-serif-editorial font-semibold text-[#60A5FA]">Maturity Index</span>
            </span>
          </h3>
          <p className="text-sm text-zinc-400 leading-relaxed">
            Composite score combining live Performance (35%), Resilience (25%), Observability (25%), and CI/CD Quality (15%). Offline engines are excluded rather than fabricated.
          </p>
        </div>

        <div className="flex items-center gap-4">
          <button
            type="button"
            onClick={fetchMultiPillar}
            disabled={isRefreshing}
            className="perf-pill-secondary px-4 py-2 text-xs"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin text-[#60A5FA]' : ''}`} />
            Re-Sync
          </button>
          <div className="perf-inner-tile px-5 py-3 text-right">
            <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Composite</div>
            <div className="flex items-baseline gap-1">
              <span className="font-mono text-2xl font-bold text-[#FB923C]">
                {composite !== null ? composite.toFixed(1) : '--'}
              </span>
              <span className="font-mono text-xs text-zinc-500">/100</span>
            </div>
          </div>
        </div>
      </div>

      {/* 4 Pillar Breakdown Cards */}
      <div className="relative z-10 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-5">
        {/* Pillar 1: Performance */}
        <div className="perf-card perf-card-lift-perf p-5 flex flex-col justify-between gap-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-zinc-100 flex items-center gap-2">
              <Zap className="h-4 w-4 text-[#FB923C]" />
              Perf &amp; Scale (OP)
            </span>
            <EditorialSparkle className="h-3.5 w-3.5" />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-baseline justify-between">
              <span className="text-3xl font-bold text-zinc-100 font-mono tracking-tight">
                {pScore !== null ? pScore.toFixed(1) : '--'}
              </span>
              <span className="rounded-full bg-[#FB923C]/12 border border-[#FB923C]/30 px-2.5 py-0.5 text-[10px] font-mono text-[#FB923C] font-semibold">
                {pScore !== null ? `+${(pPillar?.weightedContribution ?? 0).toFixed(1)} pts` : 'OFFLINE'}
              </span>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              {pComponentScore !== null && sComponentScore !== null
                ? `P-Score ${pComponentScore.toFixed(1)} (15%) + S-Score ${sComponentScore.toFixed(1)} (20%)`
                : 'Latency drift, fan-out, ML & scalability (P 15% + S 20%)'}
            </p>
          </div>
          <div className="pt-3 border-t border-white/[0.07] flex items-center justify-between text-[11px]">
            <span className={pPillar?.isLive ? 'text-emerald-400 flex items-center gap-1.5' : 'text-amber-400/80'}>
              {pPillar?.isLive ? (
                <>
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" /> Live :8000
                </>
              ) : (
                'Offline / No Telemetry'
              )}
            </span>
            <span className="font-mono text-zinc-500">
              {pPillar?.isLive ? `${Math.round((pPillar.weight ?? 0.35) * 100)}% Eff` : '35% Nom'}
            </span>
          </div>
        </div>

        {/* Pillar 2: Resilience */}
        <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-zinc-100 flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-[#60A5FA]" />
              Resilience (R)
            </span>
            <EditorialSparkle className="h-3.5 w-3.5" />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-baseline justify-between">
              <span className="text-3xl font-bold text-zinc-100 font-mono tracking-tight">
                {rScore !== null ? rScore.toFixed(1) : '--'}
              </span>
              <span className="rounded-full bg-[#60A5FA]/12 border border-[#60A5FA]/30 px-2.5 py-0.5 text-[10px] font-mono text-[#60A5FA] font-semibold">
                {rScore !== null ? `+${(rPillar?.weightedContribution ?? 0).toFixed(1)} pts` : 'OFFLINE'}
              </span>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              Chaos experiments, MTTR &amp; failover tolerance
            </p>
          </div>
          <div className="pt-3 border-t border-white/[0.07] flex items-center justify-between text-[11px]">
            <span className={rPillar?.isLive ? 'text-emerald-400' : 'text-amber-400/80'}>
              {rPillar?.isLive ? 'Live :3010' : 'Engine Offline'}
            </span>
            <span className="font-mono text-zinc-500">
              {rPillar?.isLive ? `${Math.round((rPillar.weight ?? 0.25) * 100)}% Eff` : '25% Nom'}
            </span>
          </div>
        </div>

        {/* Pillar 3: Observability */}
        <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-zinc-100 flex items-center gap-2">
              <Eye className="h-4 w-4 text-violet-400" />
              Observability (O)
            </span>
            <EditorialSparkle className="h-3.5 w-3.5" />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-baseline justify-between">
              <span className="text-3xl font-bold text-zinc-100 font-mono tracking-tight">
                {oScore !== null ? oScore.toFixed(1) : '--'}
              </span>
              <span className="rounded-full bg-violet-500/12 border border-violet-500/30 px-2.5 py-0.5 text-[10px] font-mono text-violet-300 font-semibold">
                {oScore !== null ? `+${(oPillar?.weightedContribution ?? 0).toFixed(1)} pts` : 'OFFLINE'}
              </span>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              Trace sampling coverage, Loki errors &amp; blind spots
            </p>
          </div>
          <div className="pt-3 border-t border-white/[0.07] flex items-center justify-between text-[11px]">
            <span className={oPillar?.isLive ? 'text-emerald-400' : 'text-amber-400/80'}>
              {oPillar?.isLive ? 'Live :8010' : 'Engine Offline'}
            </span>
            <span className="font-mono text-zinc-500">
              {oPillar?.isLive ? `${Math.round((oPillar.weight ?? 0.25) * 100)}% Eff` : '25% Nom'}
            </span>
          </div>
        </div>

        {/* Pillar 4: Architecture & CI/CD */}
        <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-zinc-100 flex items-center gap-2">
              <GitBranch className="h-4 w-4 text-[#F5C451]" />
              CI/CD Coupling (C)
            </span>
            <EditorialSparkle className="h-3.5 w-3.5" />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-baseline justify-between">
              <span className="text-3xl font-bold text-zinc-100 font-mono tracking-tight">
                {cScore !== null ? cScore.toFixed(1) : '--'}
              </span>
              <span className="rounded-full bg-[#F5C451]/12 border border-[#F5C451]/30 px-2.5 py-0.5 text-[10px] font-mono text-[#F5C451] font-semibold">
                {cScore !== null ? `+${(cPillar?.weightedContribution ?? 0).toFixed(1)} pts` : 'OFFLINE'}
              </span>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              PR blast radius, co-deployment &amp; XGBoost coupling
            </p>
          </div>
          <div className="pt-3 border-t border-white/[0.07] flex items-center justify-between text-[11px]">
            <span className={cPillar?.isLive ? 'text-emerald-400' : 'text-amber-400/80'}>
              {cPillar?.isLive ? 'Live :8003' : 'Engine Offline'}
            </span>
            <span className="font-mono text-zinc-500">
              {cPillar?.isLive ? `${Math.round((cPillar.weight ?? 0.15) * 100)}% Eff` : '15% Nom'}
            </span>
          </div>
        </div>
      </div>

      {/* Aggregate Formula & Contribution Bar */}
      <div className="relative z-10 perf-inner-tile p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono text-zinc-400">
          <span>Enterprise Maturity Formula {isPartial ? '(Live Pillars Renormalized)' : ''}</span>
          <span className="text-zinc-200 font-semibold">
            0.35(OP) + 0.25(R) + 0.25(O) + 0.15(C) ={' '}
            <strong className="text-[#FB923C]">{composite !== null ? composite.toFixed(1) : '--'}</strong>
          </span>
        </div>

        <div className="h-2 w-full rounded-full bg-white/[0.06] overflow-hidden flex gap-0.5">
          <div style={{ width: `${pPillar?.weightedContribution ?? 0}%` }} className="bg-[#FB923C] rounded-l-full transition-all" title="Performance Contribution" />
          <div style={{ width: `${rPillar?.weightedContribution ?? 0}%` }} className="bg-[#60A5FA] transition-all" title="Resilience Contribution" />
          <div style={{ width: `${oPillar?.weightedContribution ?? 0}%` }} className="bg-violet-400 transition-all" title="Observability Contribution" />
          <div style={{ width: `${cPillar?.weightedContribution ?? 0}%` }} className="bg-[#F5C451] rounded-r-full transition-all" title="CI/CD Contribution" />
        </div>
      </div>
    </div>
  );
};
