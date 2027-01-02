import React, { useState, useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
  Clock,
  TrendingUp,
  GitBranch,
  ShieldAlert,
  Scale,
  ArrowRight,
  Info,
  Sliders,
  RotateCcw,
  Gauge,
  Activity,
  Cpu,
  Layers,
  Maximize2,
  ShieldCheck,
  ChevronDown,
  ChevronUp,
  X
} from 'lucide-react';
import { PageContainer } from '../components/layout/PageContainer';
import { PerformanceFlowHeader, PerformanceStepFooter } from '../components/performace/PerformanceFlowNav';
import {
  EditorialHighlight,
  EditorialNodesDoodle,
  EditorialSparkle,
  ShellBackdropArc
} from '../components/performace/PerformanceEditorialAccents';
import { ScoreCalculationTree } from '../components/performace/ScoreCalculationTree';
import { TelemetryService } from '../services/telemetry';

// 15% Performance rubric weights normalized to 1.0 (sum = 15%):
// Drift 4%, Fan-Out 3%, Throughput 3%, Resource 2%, ML Anomaly 3%
const W_DRIFT = 4 / 15;
const W_FANOUT = 3 / 15;
const W_THROUGHPUT = 3 / 15;
const W_RESOURCE = 2 / 15;
const W_ANOMALY = 3 / 15;

// 20% Scalability rubric weights normalized to 1.0 (sum = 20%):
// Scaling Responsiveness 7% (0.35), Resource Elasticity 6% (0.30), Scaling Stability 7% (0.35)
const W_SCALE_RESP = 7 / 20;
const W_SCALE_ELAST = 6 / 20;
const W_SCALE_STAB = 7 / 20;
const GATE_THRESHOLD = 0.80;
const GATE_CAP = 50.0;

export const PerformanceCalculationPage: React.FC = () => {
  const [showSandbox, setShowSandbox] = useState<boolean>(false);

  // Interactive Performance Controls (15% OP — defaults match Worked Examples below)
  const [baselineP95, setBaselineP95] = useState<number>(20.0);
  const [liveP95, setLiveP95] = useState<number>(26.6);
  const [fanOutCount, setFanOutCount] = useState<number>(2);
  const [callTreeDepth, setCallTreeDepth] = useState<number>(2);
  const [isGateway, setIsGateway] = useState<boolean>(false);
  const [sequentialRatio, setSequentialRatio] = useState<number>(0.85);
  const [baselineRps, setBaselineRps] = useState<number>(500);
  const [liveRps, setLiveRps] = useState<number>(300);
  const [errorRatePct, setErrorRatePct] = useState<number>(0);
  const [cpuMillicores, setCpuMillicores] = useState<number>(800);
  const [memoryMb, setMemoryMb] = useState<number>(256);
  const [resourceRps, setResourceRps] = useState<number>(200);
  const [containerUptimeSec, setContainerUptimeSec] = useState<number>(320);
  const [decisionScore, setDecisionScore] = useState<number>(-0.05);

  // Interactive Scalability Controls (20% OP — matches backend/performance/scoring-engine/src/scalability.ts)
  const [scalingRespPenalty, setScalingRespPenalty] = useState<number>(0.18);
  const [resourceElastPenalty, setResourceElastPenalty] = useState<number>(0.25);
  const [scalingStabPenalty, setScalingStabPenalty] = useState<number>(0.20);

  // Sub-Engine 1: Historical Latency Drift (4% of OP -> 26.67% of P-Score)
  const driftCalc = useMemo(() => {
    const diff = liveP95 - baselineP95;
    const driftRatio = baselineP95 > 0 ? liveP95 / baselineP95 : 1.0;
    const driftPct = baselineP95 > 0 ? (diff / baselineP95) * 100 : 0;
    const penalty = driftRatio > 1.0 ? Math.min(1.0, Math.round((driftRatio - 1.0) * 1000) / 1000) : 0.0;
    const deductionPts = 100.0 * W_DRIFT * penalty;
    return { diff, driftRatio, driftPct, penalty, deductionPts };
  }, [baselineP95, liveP95]);

  // Sub-Engine 2: Call-Tree Fan-Out & Gateway Attenuation (3% of OP -> 20.00% of P-Score)
  const fanOutCalc = useMemo(() => {
    const sequentialWaterfallPenalty = fanOutCount >= 2 ? sequentialRatio * 0.12 : 0.0;
    const rawPenalty = Math.min(
      1.0,
      fanOutCount * 0.15 + Math.max(0, callTreeDepth - 1) * 0.10 + sequentialWaterfallPenalty
    );
    const gatewayFactor = isGateway ? 0.3 : 1.0;
    const penalty = Math.round(rawPenalty * gatewayFactor * 1000) / 1000;
    const deductionPts = 100.0 * W_FANOUT * penalty;
    return { sequentialWaterfallPenalty, rawPenalty, gatewayFactor, penalty, deductionPts };
  }, [fanOutCount, callTreeDepth, isGateway, sequentialRatio]);

  // Sub-Engine 3: Throughput Efficiency (3% of OP -> 20.00% of P-Score)
  const throughputCalc = useMemo(() => {
    const errRate = Math.min(1.0, Math.max(0.0, errorRatePct / 100));
    const successfulRps = liveRps * (1.0 - errRate);
    const retentionPct = baselineRps > 0 ? Math.min(100, (successfulRps / baselineRps) * 100) : 100;
    const rawPen =
      baselineRps > 0
        ? Math.min(1.0, Math.max(0.0, (baselineRps - successfulRps) / baselineRps))
        : errRate;
    const penalty = Math.round(rawPen * 1000) / 1000;
    const deductionPts = 100.0 * W_THROUGHPUT * penalty;
    return { successfulRps, retentionPct, penalty, deductionPts };
  }, [baselineRps, liveRps, errorRatePct]);

  // Sub-Engine 4: Resource Efficiency (2% of OP -> 13.33% of P-Score)
  const resourceCalc = useMemo(() => {
    const cpuUtil = Math.min(1.0, cpuMillicores / 1000.0);
    const memUtil = Math.min(1.0, memoryMb / 512.0);
    const utilPenalty = 0.5 * cpuUtil + 0.5 * memUtil;
    const cpuPerReq = resourceRps > 0 ? cpuMillicores / resourceRps : 0.0;
    const memPerReq = resourceRps > 0 ? memoryMb / resourceRps : 0.0;
    const costPenalty =
      resourceRps > 0
        ? 0.5 * Math.min(1.0, cpuPerReq / 10.0) + 0.5 * Math.min(1.0, memPerReq / 5.0)
        : 0.0;
    const rawPen = resourceRps > 0 ? 0.5 * utilPenalty + 0.5 * costPenalty : utilPenalty;
    const penalty = Math.round(Math.min(1.0, Math.max(0.0, rawPen)) * 1000) / 1000;
    const deductionPts = 100.0 * W_RESOURCE * penalty;
    return { cpuUtil, memUtil, cpuPerReq, memPerReq, utilPenalty, costPenalty, penalty, deductionPts };
  }, [cpuMillicores, memoryMb, resourceRps]);

  // Sub-Engine 5: Isolation Forest ML & 90s Startup Filter (3% of OP -> 20.00% of P-Score)
  const anomalyCalc = useMemo(() => {
    const isWarmedUp = containerUptimeSec >= 90;
    const rawMapped = Math.min(1.0, Math.max(0.0, 0.25 - decisionScore * 3.5));
    const penalty = isWarmedUp ? Math.round(rawMapped * 1000) / 1000 : 0.0;
    const isOutlier = isWarmedUp && decisionScore < 0;
    const deductionPts = 100.0 * W_ANOMALY * penalty;
    return { isWarmedUp, isOutlier, penalty, deductionPts };
  }, [containerUptimeSec, decisionScore]);

  // Composite Performance P-Score (15% of OP — includes critical-component gate rule >= 0.80 -> Cap 50)
  const totalDeductions =
    driftCalc.deductionPts +
    fanOutCalc.deductionPts +
    throughputCalc.deductionPts +
    resourceCalc.deductionPts +
    anomalyCalc.deductionPts;
  const maxPerfPenalty = Math.max(
    driftCalc.penalty,
    fanOutCalc.penalty,
    throughputCalc.penalty,
    resourceCalc.penalty,
    anomalyCalc.penalty
  );
  const pGateApplied = maxPerfPenalty >= GATE_THRESHOLD;
  const rawCompositePScore = Math.max(0, Math.min(100, 100.0 - totalDeductions));
  const compositePScore =
    Math.round((pGateApplied ? Math.min(rawCompositePScore, GATE_CAP) : rawCompositePScore) * 10) / 10;
  const performanceOpPts = Math.round(((compositePScore / 100) * 15.0) * 100) / 100;

  // Composite Scalability S-Score (20% of OP — matches scalability.ts + evaluateGatedPenaltyScore)
  const scalabilityCalc = useMemo(() => {
    const respDeduction = 100.0 * W_SCALE_RESP * scalingRespPenalty;
    const elastDeduction = 100.0 * W_SCALE_ELAST * resourceElastPenalty;
    const stabDeduction = 100.0 * W_SCALE_STAB * scalingStabPenalty;
    const totalScaleDeduction = respDeduction + elastDeduction + stabDeduction;
    const rawSScore = Math.max(0, Math.min(100, 100.0 - totalScaleDeduction));
    const gateApplied = Math.max(scalingRespPenalty, resourceElastPenalty, scalingStabPenalty) >= GATE_THRESHOLD;
    const gatedSScore = gateApplied ? Math.min(rawSScore, GATE_CAP) : rawSScore;
    const sScore = Math.round(gatedSScore * 10) / 10;
    const scalabilityOpPts = Math.round(((sScore / 100) * 20.0) * 100) / 100;
    return {
      respDeduction,
      elastDeduction,
      stabDeduction,
      totalScaleDeduction,
      rawSScore,
      gateApplied,
      sScore,
      scalabilityOpPts
    };
  }, [scalingRespPenalty, resourceElastPenalty, scalingStabPenalty]);

  // Combined 35% Operational Performance (OP) Rollup (matches rollupPerfScale in scalability.ts)
  const combinedOpPts = Math.round((performanceOpPts + scalabilityCalc.scalabilityOpPts) * 100) / 100;
  const combinedOpPct = Math.round(((combinedOpPts / 35.0) * 100) * 10) / 10;

  const maturityTier = useMemo(() => {
    if (compositePScore >= 85) {
      return {
        level: 4,
        label: 'Level 4: Optimized',
        color: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-400',
        summary: 'Sub-millisecond drift stability, high throughput retention, lean per-request footprint, and zero ML anomalies.'
      };
    }
    if (compositePScore >= 70) {
      return {
        level: 3,
        label: 'Level 3: Resilient & Tuned',
        color: 'border-sky-500/40 bg-sky-500/15 text-sky-400',
        summary: 'Healthy latency and throughput baselines with moderate synchronous fan-out or resource usage.'
      };
    }
    if (compositePScore >= 50) {
      return {
        level: 2,
        label: 'Level 2: Developing',
        color: 'border-amber-500/40 bg-amber-500/15 text-amber-400',
        summary: 'Noticeable call-tree amplification, throughput degradation, or CPU/RAM inefficiency requiring optimization.'
      };
    }
    return {
      level: 1,
      label: 'Level 1: Foundational',
      color: 'border-rose-500/40 bg-rose-500/15 text-rose-400',
      summary: 'Severe latency regression, deep sequential N+1 fan-out, throughput collapse, or active saturation.'
    };
  }, [compositePScore]);

  const resetToStandardExample = () => {
    setBaselineP95(20.0);
    setLiveP95(26.6);
    setFanOutCount(2);
    setCallTreeDepth(2);
    setIsGateway(false);
    setSequentialRatio(0.85);
    setBaselineRps(500);
    setLiveRps(300);
    setErrorRatePct(0);
    setCpuMillicores(800);
    setMemoryMb(256);
    setResourceRps(200);
    setContainerUptimeSec(320);
    setDecisionScore(-0.05);
    setScalingRespPenalty(0.18);
    setResourceElastPenalty(0.25);
    setScalingStabPenalty(0.20);
  };

  return (
    <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
      {/* Top Flow Stepper Header */}
      <PerformanceFlowHeader
        currentStep="pscore"
        services={TelemetryService.getCollectedServices()}
        selectedService={TelemetryService.getActiveService()}
      />

      {/* Editorial Hero Shell */}
      <section className="perf-shell p-7 sm:p-10 lg:p-12 space-y-6">
        <ShellBackdropArc />

        <div className="relative z-10 flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <span className="perf-eyebrow">Performance &amp; Scalability · Calculation Logic (35% OP)</span>
            <EditorialNodesDoodle />
            <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 px-3 py-1 text-[11px] font-medium text-sky-300">
              <Scale className="h-3 w-3" />
              AHP Validated (P: 5×5 · S: 3×3 · CR = 0.0000)
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <Link
              to="/dimensions/performance"
              className="perf-pill-secondary px-4 py-2 text-xs"
            >
              ← Back to Overview
            </Link>
            <button
              type="button"
              onClick={() => setShowSandbox((v) => !v)}
              aria-expanded={showSandbox}
              aria-controls="interactive-what-if-sandbox"
              className="perf-pill-primary px-5 py-2 text-xs"
            >
              <Sliders className="h-3.5 w-3.5" />
              {showSandbox ? 'Hide What-If Sandbox' : 'Open What-If Sandbox'}
              {showSandbox ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
        </div>

        <div className="relative z-10 space-y-3 max-w-3xl">
          <h1 className="text-3xl sm:text-4xl lg:text-[42px] font-medium tracking-[-0.03em] leading-[1.15] text-zinc-100">
            Performance &amp;{' '}
            <EditorialHighlight accent="blue" underline="wave">
              Scalability
            </EditorialHighlight>{' '}
            calculation{' '}
            <EditorialHighlight accent="perf" underline="none">
              logic
            </EditorialHighlight>
            .
          </h1>
          <p className="text-[15px] leading-[1.7] text-zinc-400">
            Complete mathematical foundation for the 35% Operational Performance (OP) dimension: 5-component Performance P-Score (15%) — Latency Drift, Fan-Out, Throughput Efficiency, Resource Efficiency, ML Anomaly — paired with 3-component Scalability S-Score (20%) — Scaling Responsiveness, Resource Elasticity, and Scaling Stability.
          </p>
        </div>
      </section>

      {/* Interactive 5-Pillar What-If Sandbox (toggled via Hero button) */}
      {showSandbox && (
      <section id="interactive-what-if-sandbox" className="perf-shell p-6 sm:p-8 lg:p-10 space-y-7">
        <ShellBackdropArc />

        <div className="relative z-10 flex flex-wrap items-start justify-between gap-4 border-b border-white/[0.07] pb-5">
          <div className="space-y-1">
            <span className="perf-eyebrow">Live Formula Explorer · 5 Sub-Components</span>
            <h2 className="text-xl sm:text-2xl font-medium flex items-center gap-2.5 text-zinc-100">
              <Sliders className="h-5 w-5 text-[#60A5FA]" />
              <span>
                Interactive{' '}
                <span className="font-serif-editorial font-semibold text-[#60A5FA]">What-If</span> Sandbox
              </span>
            </h2>
            <p className="text-xs text-zinc-400 max-w-xl pt-1">
              Adjust all 5 telemetry dimensions and 3 scalability signals below to inspect live weighted deductions, P-Score (0–100), S-Score (0–100), and combined 35% OP dimension points.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={resetToStandardExample}
              className="perf-pill-secondary px-4 py-2 text-xs"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Reset Standard Example
            </button>
            <button
              type="button"
              onClick={() => setShowSandbox(false)}
              className="perf-pill-secondary px-3.5 py-2 text-xs"
              aria-label="Hide What-If Sandbox"
            >
              <X className="h-3.5 w-3.5" /> Hide
            </button>
          </div>
        </div>

        {/* 5-Component Controls Grid */}
        <div className="relative z-10 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
          {/* 1. Drift */}
          <div className="perf-card p-5 space-y-3.5">
            <div className="flex items-center justify-between text-xs font-semibold text-[#60A5FA] uppercase tracking-wider">
              <span className="flex items-center gap-2"><TrendingUp className="h-4 w-4" /> 1. Drift (4% / 26.7%)</span>
              <span className="font-mono">-{driftCalc.deductionPts.toFixed(2)} pts</span>
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Baseline P95</span>
                <strong className="text-zinc-100">{baselineP95.toFixed(1)} ms</strong>
              </div>
              <input type="range" min="5" max="100" step="1" value={baselineP95} onChange={(e) => setBaselineP95(parseFloat(e.target.value))} className="w-full accent-[#60A5FA] cursor-pointer" />
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Live Actual P95</span>
                <strong className="text-[#60A5FA]">{liveP95.toFixed(1)} ms</strong>
              </div>
              <input type="range" min="5" max="150" step="0.2" value={liveP95} onChange={(e) => setLiveP95(parseFloat(e.target.value))} className="w-full accent-[#60A5FA] cursor-pointer" />
            </div>
            <div className="text-xs font-mono text-zinc-400 border-t border-white/[0.07] pt-2.5 flex justify-between">
              <span>Ratio / Penalty</span>
              <strong className={driftCalc.penalty > 0 ? 'text-amber-400' : 'text-emerald-400'}>
                {driftCalc.driftRatio.toFixed(2)}x (P = {driftCalc.penalty.toFixed(3)})
              </strong>
            </div>
          </div>

          {/* 2. Fan-Out */}
          <div className="perf-card p-5 space-y-3.5">
            <div className="flex items-center justify-between text-xs font-semibold text-[#FB923C] uppercase tracking-wider">
              <span className="flex items-center gap-2"><GitBranch className="h-4 w-4" /> 2. Fan-Out (3% / 20%)</span>
              <span className="font-mono">-{fanOutCalc.deductionPts.toFixed(2)} pts</span>
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Direct Fan-Out (F)</span>
                <strong className="text-zinc-100">{fanOutCount} calls</strong>
              </div>
              <input type="range" min="0" max="8" step="1" value={fanOutCount} onChange={(e) => setFanOutCount(parseInt(e.target.value))} className="w-full accent-[#FB923C] cursor-pointer" />
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Max DAG Depth (D)</span>
                <strong className="text-zinc-100">Level {callTreeDepth}</strong>
              </div>
              <input type="range" min="1" max="6" step="1" value={callTreeDepth} onChange={(e) => setCallTreeDepth(parseInt(e.target.value))} className="w-full accent-[#FB923C] cursor-pointer" />
            </div>
            <div className="space-y-2 pt-2.5 border-t border-white/[0.07] text-xs font-mono text-zinc-300">
              <div className="flex items-center justify-between gap-2">
                <span className="text-zinc-400">Pattern</span>
                <select
                  value={sequentialRatio}
                  onChange={(e) => setSequentialRatio(parseFloat(e.target.value))}
                  disabled={fanOutCount < 2}
                  className="rounded-lg border border-white/[0.12] bg-[#0B0F17] px-2 py-1 text-[11px] text-zinc-100 disabled:opacity-50"
                >
                  <option value={0.15}>Parallel (0.15)</option>
                  <option value={0.50}>Hybrid (0.50)</option>
                  <option value={0.85}>Sequential N+1 (0.85)</option>
                </select>
              </div>
              <div className="flex items-center justify-between">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input type="checkbox" checked={isGateway} onChange={(e) => setIsGateway(e.target.checked)} className="rounded accent-[#60A5FA]" />
                  <span>Gateway (0.3x)</span>
                </label>
                <strong className="text-[#FB923C]">P = {fanOutCalc.penalty.toFixed(3)}</strong>
              </div>
            </div>
          </div>

          {/* 3. Throughput Efficiency */}
          <div className="perf-card p-5 space-y-3.5">
            <div className="flex items-center justify-between text-xs font-semibold text-emerald-400 uppercase tracking-wider">
              <span className="flex items-center gap-2"><Activity className="h-4 w-4" /> 3. Throughput (3% / 20%)</span>
              <span className="font-mono">-{throughputCalc.deductionPts.toFixed(2)} pts</span>
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Normal Baseline RPS</span>
                <strong className="text-zinc-100">{baselineRps} RPS</strong>
              </div>
              <input type="range" min="50" max="1000" step="25" value={baselineRps} onChange={(e) => setBaselineRps(parseInt(e.target.value))} className="w-full accent-emerald-400 cursor-pointer" />
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Live Observed RPS</span>
                <strong className="text-emerald-400">{liveRps} RPS</strong>
              </div>
              <input type="range" min="0" max="1000" step="25" value={liveRps} onChange={(e) => setLiveRps(parseInt(e.target.value))} className="w-full accent-emerald-400 cursor-pointer" />
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Failed Request Rate</span>
                <strong className={errorRatePct > 5 ? 'text-rose-400' : 'text-zinc-200'}>{errorRatePct}%</strong>
              </div>
              <input type="range" min="0" max="50" step="1" value={errorRatePct} onChange={(e) => setErrorRatePct(parseInt(e.target.value))} className="w-full accent-emerald-400 cursor-pointer" />
            </div>
            <div className="text-xs font-mono text-zinc-400 border-t border-white/[0.07] pt-2.5 flex justify-between">
              <span>Retention {throughputCalc.retentionPct.toFixed(0)}%</span>
              <strong className="text-emerald-400">P = {throughputCalc.penalty.toFixed(3)}</strong>
            </div>
          </div>

          {/* 4. Resource Efficiency */}
          <div className="perf-card p-5 space-y-3.5">
            <div className="flex items-center justify-between text-xs font-semibold text-violet-400 uppercase tracking-wider">
              <span className="flex items-center gap-2"><Cpu className="h-4 w-4" /> 4. Resource (2% / 13.3%)</span>
              <span className="font-mono">-{resourceCalc.deductionPts.toFixed(2)} pts</span>
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>CPU Usage</span>
                <strong className="text-zinc-100">{cpuMillicores}m ({(resourceCalc.cpuUtil * 100).toFixed(0)}%)</strong>
              </div>
              <input type="range" min="50" max="1000" step="25" value={cpuMillicores} onChange={(e) => setCpuMillicores(parseInt(e.target.value))} className="w-full accent-violet-400 cursor-pointer" />
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Memory Usage</span>
                <strong className="text-zinc-100">{memoryMb} MB ({(resourceCalc.memUtil * 100).toFixed(0)}%)</strong>
              </div>
              <input type="range" min="32" max="512" step="16" value={memoryMb} onChange={(e) => setMemoryMb(parseInt(e.target.value))} className="w-full accent-violet-400 cursor-pointer" />
            </div>
            <div className="space-y-1">
              <div className="flex justify-between text-xs font-mono text-zinc-400">
                <span>Requests Handled (RPS)</span>
                <strong className="text-violet-300">{resourceRps} RPS</strong>
              </div>
              <input type="range" min="25" max="1000" step="25" value={resourceRps} onChange={(e) => setResourceRps(parseInt(e.target.value))} className="w-full accent-violet-400 cursor-pointer" />
            </div>
            <div className="text-xs font-mono text-zinc-400 border-t border-white/[0.07] pt-2.5 flex justify-between">
              <span>{resourceCalc.cpuPerReq.toFixed(2)}m/req</span>
              <strong className="text-violet-400">P = {resourceCalc.penalty.toFixed(3)}</strong>
            </div>
          </div>

          {/* 5. ML Anomaly */}
          <div className="perf-card p-5 space-y-3.5 md:col-span-2 lg:col-span-2">
            <div className="flex items-center justify-between text-xs font-semibold text-[#F5C451] uppercase tracking-wider">
              <span className="flex items-center gap-2"><ShieldAlert className="h-4 w-4" /> 5. ML Anomaly Detection (3% / 20%)</span>
              <span className="font-mono">-{anomalyCalc.deductionPts.toFixed(2)} pts</span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="space-y-1">
                <div className="flex justify-between text-xs font-mono text-zinc-400">
                  <span>IF Decision Score d(x)</span>
                  <strong className={decisionScore < 0 ? 'text-rose-400' : 'text-emerald-400'}>
                    {decisionScore >= 0 ? '+' : ''}{decisionScore.toFixed(2)}
                  </strong>
                </div>
                <input type="range" min="-0.25" max="0.15" step="0.01" value={decisionScore} onChange={(e) => setDecisionScore(parseFloat(e.target.value))} className="w-full accent-[#F5C451] cursor-pointer" />
              </div>
              <div className="space-y-1">
                <div className="flex justify-between text-xs font-mono text-zinc-400">
                  <span>Container Uptime</span>
                  <strong className={anomalyCalc.isWarmedUp ? 'text-emerald-400' : 'text-[#F5C451]'}>
                    {containerUptimeSec}s ({anomalyCalc.isWarmedUp ? '≥90s' : '<90s'})
                  </strong>
                </div>
                <input type="range" min="10" max="300" step="5" value={containerUptimeSec} onChange={(e) => setContainerUptimeSec(parseInt(e.target.value))} className="w-full accent-[#F5C451] cursor-pointer" />
              </div>
            </div>
            <div className="text-xs font-mono text-zinc-400 border-t border-white/[0.07] pt-2.5 flex justify-between">
              <span>{anomalyCalc.isWarmedUp ? (anomalyCalc.isOutlier ? 'Outlier Flagged (d < 0) · 5-min rolling smoothed' : 'Normal Inlier (d ≥ 0)') : '✓ Cao & Long 90s Startup Suppressed'}</span>
              <strong className={anomalyCalc.isWarmedUp ? 'text-[#F5C451]' : 'text-emerald-400'}>
                P = {anomalyCalc.penalty.toFixed(3)}
              </strong>
            </div>
          </div>
        </div>

        {/* Scalability (20% OP) Interactive Controls */}
        <div className="relative z-10 space-y-3 pt-2 border-t border-white/[0.07]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="perf-eyebrow text-sky-400 flex items-center gap-2">
              <Maximize2 className="h-3.5 w-3.5" /> Scalability Dimension · S-Score Controls (20% of OP · Gate Rule ≥ 0.80 → Cap 50)
            </span>
            <span className="font-mono text-xs text-zinc-400">
              S-Score: <strong className="text-sky-400">{scalabilityCalc.sScore.toFixed(1)}/100</strong>
              {scalabilityCalc.gateApplied && (
                <span className="ml-2 rounded-full border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[10px] text-rose-300">
                  Gate Cap Active (≤50)
                </span>
              )}
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
            {/* S1: Scaling Responsiveness */}
            <div className="perf-card p-5 space-y-3">
              <div className="flex items-center justify-between text-xs font-semibold text-sky-400 uppercase tracking-wider">
                <span>S1. Responsiveness (7% / 35%)</span>
                <span className="font-mono">-{scalabilityCalc.respDeduction.toFixed(2)} pts</span>
              </div>
              <div className="space-y-1">
                <div className="flex justify-between text-xs font-mono text-zinc-400">
                  <span>HPA Reaction &amp; Spin-Up Penalty</span>
                  <strong className={scalingRespPenalty >= GATE_THRESHOLD ? 'text-rose-400' : 'text-zinc-100'}>
                    {scalingRespPenalty.toFixed(2)}
                  </strong>
                </div>
                <input
                  type="range"
                  min="0"
                  max="1"
                  step="0.01"
                  value={scalingRespPenalty}
                  onChange={(e) => setScalingRespPenalty(parseFloat(e.target.value))}
                  className="w-full accent-sky-400 cursor-pointer"
                />
              </div>
              <p className="text-[11px] text-zinc-500">HPA trigger latency, replica cold spin-up lag &amp; independent scaling.</p>
            </div>

            {/* S2: Resource Elasticity */}
            <div className="perf-card p-5 space-y-3">
              <div className="flex items-center justify-between text-xs font-semibold text-cyan-400 uppercase tracking-wider">
                <span>S2. Elasticity (6% / 30%)</span>
                <span className="font-mono">-{scalabilityCalc.elastDeduction.toFixed(2)} pts</span>
              </div>
              <div className="space-y-1">
                <div className="flex justify-between text-xs font-mono text-zinc-400">
                  <span>Statefulness / Elasticity Penalty</span>
                  <strong className={resourceElastPenalty >= GATE_THRESHOLD ? 'text-rose-400' : 'text-zinc-100'}>
                    {resourceElastPenalty.toFixed(2)}
                  </strong>
                </div>
                <input
                  type="range"
                  min="0"
                  max="1"
                  step="0.01"
                  value={resourceElastPenalty}
                  onChange={(e) => setResourceElastPenalty(parseFloat(e.target.value))}
                  className="w-full accent-cyan-400 cursor-pointer"
                />
              </div>
              <p className="text-[11px] text-zinc-500">Stateless adaptation, DB-per-service isolation &amp; elastic resource scaling.</p>
            </div>

            {/* S3: Scaling Stability */}
            <div className="perf-card p-5 space-y-3">
              <div className="flex items-center justify-between text-xs font-semibold text-indigo-400 uppercase tracking-wider">
                <span>S3. Stability (7% / 35%)</span>
                <span className="font-mono">-{scalabilityCalc.stabDeduction.toFixed(2)} pts</span>
              </div>
              <div className="space-y-1">
                <div className="flex justify-between text-xs font-mono text-zinc-400">
                  <span>Peak Load / Thrashing Penalty</span>
                  <strong className={scalingStabPenalty >= GATE_THRESHOLD ? 'text-rose-400' : 'text-zinc-100'}>
                    {scalingStabPenalty.toFixed(2)}
                  </strong>
                </div>
                <input
                  type="range"
                  min="0"
                  max="1"
                  step="0.01"
                  value={scalingStabPenalty}
                  onChange={(e) => setScalingStabPenalty(parseFloat(e.target.value))}
                  className="w-full accent-indigo-400 cursor-pointer"
                />
              </div>
              <p className="text-[11px] text-zinc-500">Peak load saturation shortfall, oscillation &amp; scaling stability under surge.</p>
            </div>
          </div>
        </div>

        {/* Live Outcome Banner (Performance + Scalability = 35% OP Rollup) */}
        <div className="relative z-10 perf-card p-6 space-y-5">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="perf-inner-tile px-5 py-4 flex items-center justify-between">
              <div>
                <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Performance (P-Score · 15%)</span>
                <div className="flex items-baseline gap-1 mt-1">
                  <span className="text-3xl font-bold font-mono text-[#FB923C]">{compositePScore.toFixed(1)}</span>
                  <span className="text-xs font-mono text-zinc-500">/100</span>
                </div>
              </div>
              <div className="text-right font-mono">
                <div className="text-xs font-bold text-[#FB923C]">{performanceOpPts.toFixed(2)} / 15.0%</div>
                <div className="text-[10px] text-rose-400 mt-0.5">
                  {pGateApplied ? 'Gate ≤ 50' : `-${totalDeductions.toFixed(2)} pts`}
                </div>
              </div>
            </div>

            <div className="perf-inner-tile px-5 py-4 flex items-center justify-between border-sky-500/20">
              <div>
                <span className="text-[10px] font-mono uppercase tracking-wider text-zinc-500">Scalability (S-Score · 20%)</span>
                <div className="flex items-baseline gap-1 mt-1">
                  <span className="text-3xl font-bold font-mono text-sky-400">{scalabilityCalc.sScore.toFixed(1)}</span>
                  <span className="text-xs font-mono text-zinc-500">/100</span>
                </div>
              </div>
              <div className="text-right font-mono">
                <div className="text-xs font-bold text-sky-400">{scalabilityCalc.scalabilityOpPts.toFixed(2)} / 20.0%</div>
                <div className="text-[10px] text-zinc-400 mt-0.5">
                  {scalabilityCalc.gateApplied ? 'Gate ≤ 50' : `-${scalabilityCalc.totalScaleDeduction.toFixed(2)} pts`}
                </div>
              </div>
            </div>

            <div className="perf-inner-tile px-5 py-4 flex items-center justify-between border-emerald-500/25 bg-emerald-500/[0.04]">
              <div>
                <span className="text-[10px] font-mono uppercase tracking-wider text-emerald-300">Combined OP Score (35%)</span>
                <div className="flex items-baseline gap-1 mt-1">
                  <span className="text-3xl font-bold font-mono text-emerald-400">{combinedOpPts.toFixed(2)}</span>
                  <span className="text-xs font-mono text-zinc-500">/35.0%</span>
                </div>
              </div>
              <div className="text-right font-mono">
                <div className="text-xs font-bold text-emerald-300">{combinedOpPct.toFixed(1)}% OP</div>
                <div className="text-[10px] text-zinc-400 mt-0.5">P + S Rollup</div>
              </div>
            </div>
          </div>

          <div className="flex flex-col xl:flex-row items-start xl:items-center justify-between gap-4 border-t border-white/[0.07] pt-4">
            <div className="flex flex-wrap items-center gap-3">
              <span className={`rounded-full border px-3.5 py-1 font-mono text-xs font-semibold ${maturityTier.color}`}>
                P-Score Tier: {maturityTier.label}
              </span>
              <span className="text-xs text-zinc-400">{maturityTier.summary}</span>
            </div>

            <div className="grid grid-cols-5 gap-3 font-mono text-xs w-full xl:w-auto">
              <div className="text-center">
                <div className="text-[10px] uppercase tracking-wider text-zinc-500">Drift</div>
                <div className="text-sm font-bold text-[#60A5FA] mt-0.5">-{driftCalc.deductionPts.toFixed(1)}</div>
              </div>
              <div className="text-center">
                <div className="text-[10px] uppercase tracking-wider text-zinc-500">FanOut</div>
                <div className="text-sm font-bold text-[#FB923C] mt-0.5">-{fanOutCalc.deductionPts.toFixed(1)}</div>
              </div>
              <div className="text-center">
                <div className="text-[10px] uppercase tracking-wider text-zinc-500">Thru</div>
                <div className="text-sm font-bold text-emerald-400 mt-0.5">-{throughputCalc.deductionPts.toFixed(1)}</div>
              </div>
              <div className="text-center">
                <div className="text-[10px] uppercase tracking-wider text-zinc-500">Res</div>
                <div className="text-sm font-bold text-violet-400 mt-0.5">-{resourceCalc.deductionPts.toFixed(1)}</div>
              </div>
              <div className="text-center">
                <div className="text-[10px] uppercase tracking-wider text-zinc-500">ML</div>
                <div className="text-sm font-bold text-[#F5C451] mt-0.5">-{anomalyCalc.deductionPts.toFixed(1)}</div>
              </div>
            </div>
          </div>
        </div>
      </section>
      )}

      {/* Interactive Score Calculation Tree (Click Branches to Expand Components) */}
      <ScoreCalculationTree />

      {/* Phase 1: Master 5-Component Formula & Complete OP Assessment Structure (35%) */}
      <div id="phase-master" className="perf-card p-6 sm:p-8 space-y-6 scroll-mt-24">
        <div className="flex items-start justify-between gap-4 border-b border-white/[0.07] pb-5">
          <div className="space-y-1.5">
            <div className="flex items-center gap-3">
              <span className="w-7 h-7 rounded-full bg-[#FB923C]/15 border border-[#FB923C]/35 text-[#FB923C] flex items-center justify-center text-xs font-bold font-mono">
                1
              </span>
              <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
                Master 5-Component P-Score &amp; Complete OP Assessment Structure (35%)
              </h2>
            </div>
            <p className="text-sm text-zinc-400">
              Evaluates current service speed, coupling, throughput capacity, resource efficiency, and anomaly resilience (15%) with strict separation from Scalability (20%).
            </p>
          </div>
          <EditorialSparkle className="h-4 w-4 shrink-0" />
        </div>

        <div className="perf-inner-tile p-6 font-mono text-center space-y-3">
          <div className="perf-eyebrow text-[#FB923C]">5-Component Composite P-Score Formula</div>
          <div className="text-sm sm:text-base font-bold text-zinc-100 bg-[#0B0F17] py-3.5 px-5 rounded-2xl border border-white/[0.08] inline-block">
            P-Score = 100 × (1 − [ w_drift·P_drift + w_fanout·P_fanout + w_throughput·P_throughput + w_resource·P_resource + w_anomaly·P_anomaly ])
          </div>
          <div className="text-xs text-zinc-400 max-w-3xl mx-auto leading-relaxed font-sans">
            Normalized from the 15% Performance rubric:{' '}
            <strong className="text-[#60A5FA] font-mono">w_drift = 4/15 (26.7%)</strong>,{' '}
            <strong className="text-[#FB923C] font-mono">w_fanout = 3/15 (20.0%)</strong>,{' '}
            <strong className="text-emerald-400 font-mono">w_throughput = 3/15 (20.0%)</strong>,{' '}
            <strong className="text-violet-400 font-mono">w_resource = 2/15 (13.3%)</strong>,{' '}
            <strong className="text-[#F5C451] font-mono">w_anomaly = 3/15 (20.0%)</strong> — satisfying{' '}
            <strong className="text-emerald-400 font-mono">∑ w_i = 1.0000</strong>.
          </div>
        </div>

        {/* Updated Complete OP Assessment Structure + Non-Overlap Table */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="perf-inner-tile p-5 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold uppercase tracking-wider text-sky-300 font-mono flex items-center gap-2">
                <Layers className="h-4 w-4" /> Complete OP Assessment Structure (35%)
              </span>
              <span className="font-mono text-[11px] text-zinc-400">15% Perf + 20% Scale</span>
            </div>
            <table className="w-full text-left font-mono text-xs">
              <thead>
                <tr className="border-b border-white/[0.08] text-zinc-500">
                  <th className="py-2">Dimension</th>
                  <th className="py-2">Sub-Component</th>
                  <th className="py-2 text-right">Weight</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05] text-zinc-300">
                <tr><td className="py-2 font-semibold text-[#FB923C]">Performance (15%)</td><td className="py-2">Latency Drift</td><td className="py-2 text-right text-[#60A5FA]">4%</td></tr>
                <tr><td className="py-2" /><td className="py-2">Call-Tree Fan-Out</td><td className="py-2 text-right text-[#FB923C]">3%</td></tr>
                <tr><td className="py-2" /><td className="py-2">Throughput Efficiency</td><td className="py-2 text-right text-emerald-400">3%</td></tr>
                <tr><td className="py-2" /><td className="py-2">Resource Efficiency</td><td className="py-2 text-right text-violet-400">2%</td></tr>
                <tr><td className="py-2" /><td className="py-2">ML Anomaly Detection</td><td className="py-2 text-right text-[#F5C451]">3%</td></tr>
                <tr className="border-t border-white/[0.1]"><td className="py-2 font-semibold text-sky-400">Scalability (20%)</td><td className="py-2">Scaling Responsiveness</td><td className="py-2 text-right text-sky-300">7%</td></tr>
                <tr><td className="py-2" /><td className="py-2">Resource Elasticity</td><td className="py-2 text-right text-sky-300">6%</td></tr>
                <tr><td className="py-2" /><td className="py-2">Scaling Stability</td><td className="py-2 text-right text-sky-300">7%</td></tr>
                <tr className="border-t border-white/[0.12] font-bold text-zinc-100">
                  <td colSpan={2} className="py-2.5">Total Operational Performance (OP)</td>
                  <td className="py-2.5 text-right text-emerald-400">35%</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="perf-inner-tile p-5 space-y-3">
            <div className="text-xs font-bold uppercase tracking-wider text-emerald-400 font-mono">
              Zero-Overlap Boundary: Performance vs. Scalability
            </div>
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-white/[0.08] font-mono text-zinc-500">
                  <th className="py-2 pr-3">Performance (Current Efficiency)</th>
                  <th className="py-2">Scalability (Load Growth)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05] text-zinc-300">
                <tr><td className="py-2.5 pr-3">Current response-time drift vs baseline</td><td className="py-2.5 text-zinc-400">Response time under increasing load</td></tr>
                <tr><td className="py-2.5 pr-3">Current successful throughput (RPS)</td><td className="py-2.5 text-zinc-400">Throughput growth with added capacity</td></tr>
                <tr><td className="py-2.5 pr-3">Current CPU &amp; RAM efficiency per request</td><td className="py-2.5 text-zinc-400">Resource elasticity &amp; HPA adaptation</td></tr>
                <tr><td className="py-2.5 pr-3">Inter-service call-tree fan-out overhead</td><td className="py-2.5 text-zinc-400">Scaling across service dependencies</td></tr>
                <tr><td className="py-2.5 pr-3">Runtime performance anomalies</td><td className="py-2.5 text-zinc-400">Scaling behaviour &amp; thrashing anomalies</td></tr>
              </tbody>
            </table>
            <p className="text-[11px] text-zinc-400 leading-relaxed pt-1">
              Example: <strong className="text-zinc-200">Performance</strong> checks whether a service delivers 100ms latency &amp; lean CPU/req right now;{' '}
              <strong className="text-sky-300">Scalability</strong> checks whether it scales smoothly from 100 RPS to 1,000 RPS without double-counting static resource efficiency.
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-5 text-xs">
          <div className="perf-inner-tile p-5 space-y-2">
            <div className="font-bold text-zinc-200 font-mono">Cluster Aggregation &amp; 1-Hour Maturity Smoothing</div>
            <p className="text-zinc-400 leading-relaxed">
              <strong className="text-zinc-200">Overall P-Score</strong> averages all active services with telemetry.
              The engine records 1 snapshot per minute (up to 60 points) and derives the cluster <strong className="text-zinc-200">Maturity Tier</strong> from
              the trailing <strong className="text-[#60A5FA] font-mono">60-minute rolling mean (maturityScore)</strong>.
            </p>
          </div>
          <div className="perf-inner-tile p-5 space-y-1.5 font-mono">
            <div className="font-bold text-zinc-200 mb-1">Maturity Tier Classification Thresholds</div>
            <div className="flex justify-between text-emerald-400"><span>≥ 85.0</span><span>Level 4: Optimized (Proactive &amp; Self-Optimizing)</span></div>
            <div className="flex justify-between text-sky-400"><span>70.0 – 84.9</span><span>Level 3: Resilient &amp; Tuned (Managed)</span></div>
            <div className="flex justify-between text-amber-400"><span>50.0 – 69.9</span><span>Level 2: Developing (Reactive)</span></div>
            <div className="flex justify-between text-rose-400"><span>&lt; 50.0</span><span>Level 1: Foundational (Unoptimized / High Risk)</span></div>
          </div>
        </div>
      </div>

      {/* Phase 2: Sub-Engine 1 — Latency Drift */}
      <div id="phase-drift" className="perf-card p-6 sm:p-8 space-y-6 scroll-mt-24">
        <div className="border-b border-white/[0.07] pb-5 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-sky-500/15 border border-sky-500/35 text-sky-300 flex items-center justify-center text-xs font-bold font-mono">
              2
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Sub-Engine 1: Historical Latency Drift (4% OP · 26.67% of P-Score)
            </h2>
          </div>
          <p className="text-sm text-zinc-400">
            Compares live Prometheus P95 latency against the moving average of persisted deployment baselines, with OLS regression forecasting future SLA breaches.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="perf-inner-tile p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-[#60A5FA] font-mono">1. Mathematical Logic</h4>
            <div className="rounded-xl bg-[#0B0F17] p-3.5 font-mono text-xs text-zinc-100 border border-white/[0.08] space-y-1.5">
              <div>Drift_Ratio = P95_live ÷ P95_baseline</div>
              <div>P_drift = min(1.0, max(0.0, Drift_Ratio − 1.0))</div>
              <div>Deduction = (4 ÷ 15) × 100 × P_drift = 26.67 × P_drift</div>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              • If Drift_Ratio ≤ 1.00: <strong className="text-emerald-400">P_drift = 0.000</strong> (NO_DRIFT)
              <br />• Linear saturation: +100% latency regression (2.0x baseline) = <strong className="text-rose-400">P_drift = 1.000</strong>
              <br />• Bands: &lt;0.15 NO_DRIFT · ≥0.15 SLIGHT · ≥0.40 MODERATE · ≥0.70 CRITICAL.
            </p>
          </div>

          <div className="rounded-2xl border border-sky-500/25 bg-sky-500/[0.05] p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-[#60A5FA] font-mono">2. Concrete Worked Example</h4>
            <div className="space-y-2 font-mono text-xs">
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Baseline / Live P95</span> <strong className="text-zinc-100">20.0 ms → 26.6 ms</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Drift Ratio</span> <strong className="text-[#F5C451]">26.6 ÷ 20.0 = 1.330 (+33.0%)</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Normalized Penalty P_drift</span> <strong className="text-[#60A5FA]">0.330 (SLIGHT_DRIFT)</strong></div>
              <div className="flex justify-between pt-1 font-bold text-rose-400"><span>Final Deduction (26.67 × 0.330)</span> <span>−8.80 points</span></div>
            </div>
          </div>
        </div>
      </div>

      {/* Phase 3: Sub-Engine 2 — Call-Tree Fan-Out */}
      <div id="phase-fanout" className="perf-card p-6 sm:p-8 space-y-6 scroll-mt-24">
        <div className="border-b border-white/[0.07] pb-5 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-[#FB923C]/15 border border-[#FB923C]/35 text-[#FB923C] flex items-center justify-center text-xs font-bold font-mono">
              3
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Sub-Engine 2: Call-Tree Fan-Out &amp; Gateway Attenuation (3% OP · 20.0% of P-Score)
            </h2>
          </div>
          <p className="text-sm text-zinc-400">
            Measures inter-service communication overhead from Jaeger traces / Docker topology, penalizing wide fan-out, deep chains, and sequential N+1 waterfalls while attenuating legitimate API Gateways.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="perf-inner-tile p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-[#FB923C] font-mono">1. Mathematical Logic</h4>
            <div className="rounded-xl bg-[#0B0F17] p-3.5 font-mono text-xs text-zinc-100 border border-white/[0.08] space-y-1.5">
              <div>P_seq = (F ≥ 2) ? R_seq × 0.12 : 0.0</div>
              <div>P_raw = min(1.0, F × 0.15 + (D − 1) × 0.10 + P_seq)</div>
              <div>P_fanout = P_raw × α_gateway  →  Deduction = 20.0 × P_fanout</div>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              • <strong className="text-[#60A5FA]">α_gateway = 0.3x</strong> for API Gateways, Ingress, Edge-Proxies, and BFFs (1.0x standard).
              <br />• <strong className="text-[#F5C451]">R_seq</strong>: Parallel 0.15, Hybrid 0.50, Sequential N+1 0.85 (or live Jaeger span overlap).
            </p>
          </div>

          <div className="rounded-2xl border border-[#FB923C]/25 bg-[#FB923C]/[0.05] p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-[#FB923C] font-mono">2. Concrete Worked Example</h4>
            <div className="space-y-2 font-mono text-xs">
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Fan-Out (F=2) + Depth (D=2)</span> <strong className="text-zinc-100">0.300 + 0.100 = 0.400</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Sequential N+1 (R_seq=0.85)</span> <strong className="text-rose-400">+0.102 → P_raw = 0.502</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Normalized Penalty P_fanout (α=1.0)</span> <strong className="text-[#FB923C]">0.502 (HIGH)</strong></div>
              <div className="flex justify-between pt-1 font-bold text-rose-400"><span>Final Deduction (20.0 × 0.502)</span> <span>−10.04 points</span></div>
            </div>
          </div>
        </div>
      </div>

      {/* Phase 4: Sub-Engine 3 — Throughput Efficiency (NEW) */}
      <div id="phase-throughput" className="perf-card p-6 sm:p-8 space-y-6 scroll-mt-24">
        <div className="border-b border-white/[0.07] pb-5 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 flex items-center justify-center text-xs font-bold font-mono">
              4
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Sub-Engine 3: Throughput Efficiency (3% OP · 20.0% of P-Score)
            </h2>
          </div>
          <p className="text-sm text-zinc-400">
            Measures actual request processing capacity (RPS), error-adjusted successful throughput, and throughput degradation under load — completely independent of P95 latency drift.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="perf-inner-tile p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-emerald-400 font-mono">1. Mathematical Logic</h4>
            <div className="rounded-xl bg-[#0B0F17] p-3.5 font-mono text-xs text-zinc-100 border border-white/[0.08] space-y-1.5">
              <div>RPS_successful = RPS_live × (1 − Error_Rate)</div>
              <div>P_throughput = clamp((RPS_baseline − RPS_successful) ÷ RPS_baseline, 0, 1)</div>
              <div>Deduction = (3 ÷ 15) × 100 × P_throughput = 20.0 × P_throughput</div>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              • Tracks per-service healthy peak RPS as <strong className="text-zinc-200 font-mono">RPS_baseline</strong>.
              <br />• If workload increases and successful throughput falls (e.g. 500 → 300 RPS), capacity retention drops to 60%, yielding <strong className="text-amber-300">P_throughput = 0.400</strong>.
              <br />• Bands: &lt;0.15 OPTIMAL · ≥0.15 MODERATE_DROP · ≥0.40 DEGRADED · ≥0.70 CRITICAL_DROP.
            </p>
          </div>

          <div className="rounded-2xl border border-emerald-500/25 bg-emerald-500/[0.05] p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-emerald-400 font-mono">2. Concrete Worked Example</h4>
            <div className="space-y-2 font-mono text-xs">
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Normal Workload Baseline</span> <strong className="text-zinc-100">500 RPS</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>High Workload Observed</span> <strong className="text-emerald-300">300 RPS (0% errors)</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Capacity Retention</span> <strong className="text-amber-300">300 ÷ 500 = 60.0%</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Normalized Penalty P_throughput</span> <strong className="text-emerald-400">0.400 (DEGRADED)</strong></div>
              <div className="flex justify-between pt-1 font-bold text-rose-400"><span>Final Deduction (20.0 × 0.400)</span> <span>−8.00 points</span></div>
            </div>
          </div>
        </div>
      </div>

      {/* Phase 5: Sub-Engine 4 — Resource Efficiency (NEW) */}
      <div id="phase-resource" className="perf-card p-6 sm:p-8 space-y-6 scroll-mt-24">
        <div className="border-b border-white/[0.07] pb-5 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-violet-500/15 border border-violet-500/35 text-violet-300 flex items-center justify-center text-xs font-bold font-mono">
              5
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Sub-Engine 4: Resource Efficiency (2% OP · 13.33% of P-Score)
            </h2>
          </div>
          <p className="text-sm text-zinc-400">
            Evaluates current CPU and Memory utilization normalized by throughput (CPU/request and RAM/request) — distinguishing efficient high-throughput services from wasteful ones at identical utilization.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="perf-inner-tile p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-violet-400 font-mono">1. Mathematical Logic</h4>
            <div className="rounded-xl bg-[#0B0F17] p-3.5 font-mono text-xs text-zinc-100 border border-white/[0.08] space-y-1.5">
              <div>P_util = 0.5 × (CPU_m ÷ 1000) + 0.5 × (RAM_MB ÷ 512)</div>
              <div>P_cost = 0.5 × min(1, (CPU_m÷RPS)÷10) + 0.5 × min(1, (RAM_MB÷RPS)÷5)</div>
              <div>P_resource = (RPS &gt; 0) ? 0.5·P_util + 0.5·P_cost : P_util</div>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              • <strong className="text-emerald-400">Service A (80% CPU, 1000 RPS):</strong> 0.80m CPU/req → <strong className="font-mono text-emerald-300">P_resource = 0.358</strong> (−4.77 pts).
              <br />• <strong className="text-amber-400">Service B (80% CPU, 200 RPS):</strong> 4.00m CPU/req → <strong className="font-mono text-amber-300">P_resource = 0.489</strong> (−6.52 pts).
              <br />• Same 80% CPU utilization, yet Service A scores higher because it processes 5× more work per core!
            </p>
          </div>

          <div className="rounded-2xl border border-violet-500/25 bg-violet-500/[0.05] p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-violet-400 font-mono">2. Concrete Worked Example (Service B)</h4>
            <div className="space-y-2 font-mono text-xs">
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Utilization (800m CPU, 256MB RAM)</span> <strong className="text-zinc-100">P_util = 0.650</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Per-Request Cost @ 200 RPS</span> <strong className="text-violet-300">4.00m/req · 1.28MB/req</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Cost Penalty P_cost</span> <span className="text-zinc-300">0.5×0.400 + 0.5×0.256 = 0.328</span></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Normalized Penalty P_resource</span> <strong className="text-violet-400">0.489 (INEFFICIENT)</strong></div>
              <div className="flex justify-between pt-1 font-bold text-rose-400"><span>Final Deduction (13.33 × 0.489)</span> <span>−6.52 points</span></div>
            </div>
          </div>
        </div>
      </div>

      {/* Phase 6: Sub-Engine 5 — Isolation Forest ML */}
      <div id="phase-anomaly" className="perf-card p-6 sm:p-8 space-y-6 scroll-mt-24">
        <div className="border-b border-white/[0.07] pb-5 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-[#F5C451]/15 border border-[#F5C451]/35 text-[#F5C451] flex items-center justify-center text-xs font-bold font-mono">
              6
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Sub-Engine 5: Isolation Forest ML &amp; 90s Startup Filter (3% OP · 20.0% of P-Score)
            </h2>
          </div>
          <p className="text-sm text-zinc-400">
            100-tree Isolation Forest (DeathStarBench pre-trained Causal Baseline-Calibrated 30s-Rolling live model + canonical 4D fallback) using centralized per-service limits/SLOs, HTTP request error rate, Cao &amp; Long 90s cold-start suppression, and XAI ablation.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="perf-inner-tile p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-[#F5C451] font-mono">1. Mathematical Logic</h4>
            <div className="rounded-xl bg-[#0B0F17] p-3.5 font-mono text-xs text-zinc-100 border border-white/[0.08] space-y-1.5">
              <div>P_anomaly = (uptime &lt; 90s) ? 0.0 : clamp(0.25 − 3.5 × d(x), 0.0, 1.0)</div>
              <div>Deduction = (3 ÷ 15) × 100 × P_anomaly = 20.0 × P_anomaly</div>
            </div>
            <p className="text-xs text-zinc-400 leading-relaxed">
              • Centralized <strong className="font-mono text-zinc-200">FeatureNormalizer</strong> computes <strong className="font-mono text-zinc-200">[CPU÷CPU_limit, RAM÷RAM_limit, P95÷Latency_SLO, FailedReq÷TotalReq]</strong> and causal 30s rolling relative features (keeping OOM/packet drops/Loki logs strictly separate).
              <br />• <strong className="text-emerald-400">90s Startup Filter &amp; One-Sided Guard:</strong> suppresses pod cold-start spikes (&lt;90s) and healthy nominal lower-tail points to 0.0.
            </p>
          </div>

          <div className="rounded-2xl border border-[#F5C451]/25 bg-[#F5C451]/[0.05] p-6 space-y-3.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-[#F5C451] font-mono">2. Concrete Worked Example</h4>
            <div className="space-y-2 font-mono text-xs">
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Container Uptime</span> <strong className="text-emerald-400">320s (≥ 90s Warmup Passed)</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Decision Function d(x)</span> <strong className="text-rose-400">−0.0500 (Outlier: d &lt; 0)</strong></div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Normalized Penalty P_anomaly</span> <strong className="text-[#F5C451]">0.425</strong></div>
              <div className="flex justify-between pt-1 font-bold text-rose-400"><span>Final Deduction (20.0 × 0.425)</span> <span>−8.50 points</span></div>
            </div>
          </div>
        </div>
      </div>

      {/* Phase 7: Scalability Dimension (S-Score · 20% OP) & Combined 35% Rollup */}
      <div id="phase-scalability" className="perf-card p-6 sm:p-8 space-y-6 scroll-mt-24">
        <div className="border-b border-white/[0.07] pb-5 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-sky-500/15 border border-sky-500/35 text-sky-300 flex items-center justify-center text-xs font-bold font-mono">
              7
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Scalability Dimension (S-Score · 20% OP) &amp; Combined 35% OP Rollup
            </h2>
          </div>
          <p className="text-sm text-zinc-400">
            Evaluates load-growth readiness independently of steady-state performance using three gated penalty signals (7% + 6% + 7% = 20%), then rolls up with P-Score (15%) into the 35% OP dimension.
          </p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="perf-inner-tile p-6 space-y-4">
            <h4 className="text-xs font-bold uppercase tracking-wider text-sky-400 font-mono flex items-center gap-2">
              <Maximize2 className="h-4 w-4" /> 1. Scalability S-Score &amp; Critical Gate Formula
            </h4>
            <div className="rounded-xl bg-[#0B0F17] p-3.5 font-mono text-xs text-zinc-100 border border-white/[0.08] space-y-1.5">
              <div>S-Score_raw = 100 × (1 − [ 0.35·P_resp + 0.30·P_elast + 0.35·P_stab ])</div>
              <div>If max(P_resp, P_elast, P_stab) ≥ 0.80  ⇒  S-Score = min(S-Score_raw, 50.0)</div>
            </div>
            <div className="space-y-2 text-xs text-zinc-400 leading-relaxed">
              <div>• <strong className="text-sky-300 font-mono">Scaling Responsiveness (7% OP → 35%):</strong> max(LagPenalty(15s→90s), ReactionStallPenalty, NoHpaPenalty [0.45 single / 0.30 multi when HPA absent]).</div>
              <div>• <strong className="text-cyan-300 font-mono">Resource Elasticity (6% OP → 30%):</strong> max(0.65·ProportionalityGap + 0.35·HeadroomPenalty, StaticPenalty [0.50 single / 0.35 multi without HPA]).</div>
              <div>• <strong className="text-indigo-300 font-mono">Scaling Stability (7% OP → 35%):</strong> max(FlappingPenalty, 0.65·Flapping + 0.35·Churn, UnverifiedStaticPenalty [0.30 single / 0.20 multi without HPA]).</div>
              <div className="flex items-start gap-2 rounded-xl border border-amber-500/25 bg-amber-500/[0.06] p-3 text-amber-200/90 mt-2">
                <ShieldCheck className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" />
                <span>
                  <strong>Critical-Component Gate Rule:</strong> Prevents additive masking — if any single scalability signal hits ≥ 0.80 (severe failure), S-Score is capped at <strong>50.0</strong> (Developing max).
                </span>
              </div>
            </div>
          </div>

          <div className="rounded-2xl border border-sky-500/25 bg-sky-500/[0.05] p-6 space-y-4">
            <h4 className="text-xs font-bold uppercase tracking-wider text-sky-300 font-mono">
              2. Scalability Worked Example &amp; 35% OP Rollup
            </h4>
            <div className="space-y-2 font-mono text-xs">
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400">
                <span>S1. Scaling Responsiveness (P = 0.18)</span>
                <strong className="text-rose-400">35 × 0.18 = −6.30 pts</strong>
              </div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400">
                <span>S2. Resource Elasticity (P = 0.25)</span>
                <strong className="text-rose-400">30 × 0.25 = −7.50 pts</strong>
              </div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400">
                <span>S3. Scaling Stability (P = 0.20)</span>
                <strong className="text-rose-400">35 × 0.20 = −7.00 pts</strong>
              </div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400">
                <span>Gate Check (max = 0.25 &lt; 0.80)</span>
                <strong className="text-emerald-400">Not Triggered (Gate = False)</strong>
              </div>
              <div className="flex justify-between border-b border-white/[0.07] pb-2 font-bold text-sky-300">
                <span>Final S-Score = 100.0 − 20.80</span>
                <span>79.2 / 100 (→ 15.84 / 20.0%)</span>
              </div>
              <div className="rounded-xl bg-[#0B0F17] p-3 border border-white/[0.08] space-y-1 text-[11px]">
                <div className="text-zinc-400">Combined 35% OP Rollup Formula:</div>
                <div className="text-zinc-100">OP_Pts = (P-Score÷100)×15 + (S-Score÷100)×20</div>
                <div className="text-emerald-400 font-bold">8.72 (Perf) + 15.84 (Scale) = 24.56 / 35.0% (70.2% OP)</div>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Phase 8: 5x5 Saaty AHP Mathematical Proof */}
      <div className="perf-card p-6 sm:p-8 space-y-6">
        <div className="border-b border-white/[0.07] pb-5 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 flex items-center justify-center text-xs font-bold font-mono">
              8
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Saaty Analytic Hierarchy Process (AHP) Validation (P: 5×5 · S: 3×3)
            </h2>
          </div>
          <p className="text-sm text-zinc-400">
            Validates both the 5-component P-Score rubric (4% / 3% / 3% / 2% / 3% of 15%, RI = 1.12) and the 3-component S-Score rubric (7% / 6% / 7% of 20%, RI = 0.58). Default rubric weights use exact continuous reciprocal ratios (<span className="font-mono">a_ij = w_i / w_j</span>) so the principal eigenvector reproduces the rubric exactly; custom expert overrides validate arbitrary Saaty 1–9 pairwise judgments against <span className="font-mono">CR &lt; 0.10</span>.
          </p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="perf-inner-tile p-5 overflow-x-auto font-mono text-xs">
            <div className="perf-eyebrow mb-3">5×5 Exact Rubric Ratio Matrix A = [w_i / w_j]</div>
            <table className="w-full text-right">
              <thead>
                <tr className="text-zinc-500 border-b border-white/[0.07]">
                  <th className="text-left py-2">Criterion</th>
                  <th className="py-2">C1</th>
                  <th className="py-2">C2</th>
                  <th className="py-2">C3</th>
                  <th className="py-2">C4</th>
                  <th className="py-2">C5</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05] text-zinc-200">
                <tr><td className="text-left py-2 font-semibold text-[#60A5FA]">C1 Drift (4%)</td><td>1.00</td><td>1.33</td><td>1.33</td><td>2.00</td><td>1.33</td></tr>
                <tr><td className="text-left py-2 font-semibold text-[#FB923C]">C2 FanOut (3%)</td><td>0.75</td><td>1.00</td><td>1.00</td><td>1.50</td><td>1.00</td></tr>
                <tr><td className="text-left py-2 font-semibold text-emerald-400">C3 Throughput (3%)</td><td>0.75</td><td>1.00</td><td>1.00</td><td>1.50</td><td>1.00</td></tr>
                <tr><td className="text-left py-2 font-semibold text-violet-400">C4 Resource (2%)</td><td>0.50</td><td>0.67</td><td>0.67</td><td>1.00</td><td>0.67</td></tr>
                <tr><td className="text-left py-2 font-semibold text-[#F5C451]">C5 ML Anomaly (3%)</td><td>0.75</td><td>1.00</td><td>1.00</td><td>1.50</td><td>1.00</td></tr>
              </tbody>
            </table>
          </div>

          <div className="rounded-2xl border border-emerald-500/25 bg-emerald-500/[0.05] p-6 space-y-2.5 font-mono text-xs">
            <div className="text-xs uppercase tracking-wider text-emerald-400 font-bold mb-2">
              Eigenvalue &amp; Consistency Ratio (CR) Proof (n = 5)
            </div>
            <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Principal Eigenvector</span> <strong className="text-zinc-100">[26.7%, 20.0%, 20.0%, 13.3%, 20.0%]</strong></div>
            <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Principal Eigenvalue (λ_max)</span> <strong className="text-zinc-100">5.0000</strong></div>
            <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Consistency Index CI = (λ_max − 5) ÷ 4</span> <strong className="text-zinc-100">0.0000</strong></div>
            <div className="flex justify-between border-b border-white/[0.07] pb-2 text-zinc-400"><span>Saaty Random Index (RI, n=5)</span> <strong className="text-zinc-100">1.120</strong></div>
            <div className="flex justify-between border-b border-white/[0.07] pb-2 pt-1 font-bold">
              <span className="text-zinc-100">Consistency Ratio CR = CI ÷ RI</span>
              <span className="text-emerald-400">0.0000 (&lt; 0.10)</span>
            </div>
            <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/25 p-3.5 text-xs font-sans text-emerald-200 mt-3 leading-relaxed">
              ✓ <strong>Validated:</strong> Exact continuous ratios (<span className="font-mono">a_ji = 1/a_ij</span>) prevent integer-snapping distortion (such as 4/3 → 1.0 or 7/6 → 1.0) so default eigenvectors match the rubric weights identically, while custom Saaty 1–9 matrices dynamically compute <span className="font-mono">λ_max</span> and verify <strong className="font-mono">CR &lt; 0.10</strong>.
            </div>
          </div>
        </div>
      </div>

      {/* Phase 9: Apdex & Tail Latency */}
      <div className="perf-card p-6 sm:p-8 space-y-6">
        <div className="border-b border-white/[0.07] pb-5 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 flex items-center justify-center text-xs font-bold font-mono">
              9
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Companion UX Metrics: Apdex SLA &amp; Tail Latency Amplification
            </h2>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 font-mono text-xs">
          <div className="perf-inner-tile p-6 space-y-3">
            <h4 className="text-xs font-bold uppercase tracking-wider text-emerald-400 flex items-center gap-2">
              <Gauge className="h-4 w-4" /> Apdex v1.1 Score (T = 0.5 × SLO, 4T = 2 × SLO)
            </h4>
            <div className="rounded-xl bg-[#0B0F17] p-3.5 text-zinc-100 border border-white/[0.08]">
              Apdex = clamp((Satisfied + 0.5 × Tolerating) × (1 − HTTP_ErrorRate), 0, 1)
            </div>
            <p className="text-zinc-500 font-sans text-xs">
              Computed from Prometheus cumulative latency histogram buckets (exact linear CDF) or calibrated Log-Normal CDF fallback; failed HTTP requests count as frustrated. Rating: ≥ 0.94 (EXCELLENT), ≥ 0.85 (GOOD), ≥ 0.70 (FAIR), &lt; 0.70 (POOR).
            </p>
          </div>
          <div className="perf-inner-tile p-6 space-y-3">
            <h4 className="text-xs font-bold uppercase tracking-wider text-[#60A5FA] flex items-center gap-2">
              <Clock className="h-4 w-4" /> Tail-Latency Amplification Ratio
            </h4>
            <div className="rounded-xl bg-[#0B0F17] p-3.5 text-zinc-100 border border-white/[0.08]">
              Tail_Ratio = P99_Latency ÷ P95_Latency
            </div>
            <p className="text-zinc-500 font-sans text-xs">
              Healthy systems stay below 1.5x. Ratios &gt; 2.0x signal GC pauses, DB locks, or thread starvation.
            </p>
          </div>
        </div>
      </div>

      {/* Phase 10: Complete Performance & Scalability (35% OP) Synthesis Table */}
      <div className="perf-card overflow-hidden">
        <div className="border-b border-white/[0.07] px-6 py-6 sm:px-8 space-y-1.5">
          <div className="flex items-center gap-3">
            <span className="w-7 h-7 rounded-full bg-[#FB923C]/15 border border-[#FB923C]/35 text-[#FB923C] flex items-center justify-center text-xs font-bold font-mono">
              10
            </span>
            <h2 className="font-serif-editorial text-xl font-semibold text-zinc-100">
              Complete OP Synthesis: Performance (15%) + Scalability (20%) = 35%
            </h2>
          </div>
          <p className="text-sm text-zinc-400">
            End-to-end breakdown showing how all 5 Performance sub-engines and 3 Scalability sub-components roll up into the 35% Operational Performance score for order-service-1.
          </p>
        </div>

        <div className="p-6 sm:p-8 space-y-6">
          <div className="overflow-x-auto">
            <table className="w-full text-left font-mono text-xs">
              <thead>
                <tr className="border-b border-white/[0.07] text-zinc-500 uppercase tracking-wider text-[11px]">
                  <th className="py-3.5 pr-4">Sub-Engine Signal</th>
                  <th className="py-3.5 pr-4">Raw Telemetry Value</th>
                  <th className="py-3.5 pr-4">Normalized Penalty</th>
                  <th className="py-3.5 pr-4">OP / P-Score Weight</th>
                  <th className="py-3.5 text-right">Points Deducted</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05]">
                <tr>
                  <td className="py-4 pr-4 font-semibold text-[#60A5FA]">1. Latency Drift</td>
                  <td className="py-4 pr-4 text-zinc-400">Live 26.6ms vs Base 20.0ms (Ratio 1.330)</td>
                  <td className="py-4 pr-4 text-zinc-200">P_drift = 0.330</td>
                  <td className="py-4 pr-4 text-zinc-500">4% / 15% (26.67%)</td>
                  <td className="py-4 text-right font-bold text-rose-400">−8.80 pts</td>
                </tr>
                <tr>
                  <td className="py-4 pr-4 font-semibold text-[#FB923C]">2. Call-Tree Fan-Out</td>
                  <td className="py-4 pr-4 text-zinc-400">F=2, Depth 2, Sequential N+1 (R_seq=0.85)</td>
                  <td className="py-4 pr-4 text-zinc-200">P_fanout = 0.502</td>
                  <td className="py-4 pr-4 text-zinc-500">3% / 15% (20.00%)</td>
                  <td className="py-4 text-right font-bold text-rose-400">−10.04 pts</td>
                </tr>
                <tr>
                  <td className="py-4 pr-4 font-semibold text-emerald-400">3. Throughput Efficiency</td>
                  <td className="py-4 pr-4 text-zinc-400">300 RPS vs 500 RPS baseline (0% err)</td>
                  <td className="py-4 pr-4 text-zinc-200">P_throughput = 0.400</td>
                  <td className="py-4 pr-4 text-zinc-500">3% / 15% (20.00%)</td>
                  <td className="py-4 text-right font-bold text-rose-400">−8.00 pts</td>
                </tr>
                <tr>
                  <td className="py-4 pr-4 font-semibold text-violet-400">4. Resource Efficiency</td>
                  <td className="py-4 pr-4 text-zinc-400">800m CPU, 256MB RAM @ 200 RPS (4.0m/req)</td>
                  <td className="py-4 pr-4 text-zinc-200">P_resource = 0.489</td>
                  <td className="py-4 pr-4 text-zinc-500">2% / 15% (13.33%)</td>
                  <td className="py-4 text-right font-bold text-rose-400">−6.52 pts</td>
                </tr>
                <tr>
                  <td className="py-4 pr-4 font-semibold text-[#F5C451]">5. ML Anomaly Detection</td>
                  <td className="py-4 pr-4 text-zinc-400">d(x) = −0.050 (Uptime 320s ≥ 90s)</td>
                  <td className="py-4 pr-4 text-zinc-200">P_anomaly = 0.425</td>
                  <td className="py-4 pr-4 text-zinc-500">3% / 15% (20.00%)</td>
                  <td className="py-4 text-right font-bold text-rose-400">−8.50 pts</td>
                </tr>
                <tr className="bg-white/[0.025] font-bold border-t border-white/[0.08]">
                  <td colSpan={4} className="py-4 px-3 text-zinc-100">
                    Total Penalty Deductions (8.80 + 10.04 + 8.00 + 6.52 + 8.50)
                  </td>
                  <td className="py-4 px-3 text-right text-rose-400 font-mono text-sm">−41.86 pts</td>
                </tr>
                <tr className="bg-[#FB923C]/[0.08] font-bold border-t border-[#FB923C]/25">
                  <td colSpan={4} className="py-4 px-3 text-zinc-100 text-sm">
                    Performance P-Score = round(100.00 − 41.86, 1)  (→ 8.72 / 15.0% OP)
                  </td>
                  <td className="py-4 px-3 text-right text-[#FB923C] font-mono text-base">58.1 / 100</td>
                </tr>
                <tr className="border-t border-white/[0.12]">
                  <td className="py-4 pr-4 font-semibold text-sky-400">S1. Scaling Responsiveness</td>
                  <td className="py-4 pr-4 text-zinc-400">HPA reaction &amp; replica spin-up lag</td>
                  <td className="py-4 pr-4 text-zinc-200">P_resp = 0.180</td>
                  <td className="py-4 pr-4 text-zinc-500">7% / 20% (35.0%)</td>
                  <td className="py-4 text-right font-bold text-rose-400">−6.30 pts</td>
                </tr>
                <tr>
                  <td className="py-4 pr-4 font-semibold text-cyan-400">S2. Resource Elasticity</td>
                  <td className="py-4 pr-4 text-zinc-400">Statelessness &amp; elastic resource adaptation</td>
                  <td className="py-4 pr-4 text-zinc-200">P_elast = 0.250</td>
                  <td className="py-4 pr-4 text-zinc-500">6% / 20% (30.0%)</td>
                  <td className="py-4 text-right font-bold text-rose-400">−7.50 pts</td>
                </tr>
                <tr>
                  <td className="py-4 pr-4 font-semibold text-indigo-400">S3. Scaling Stability</td>
                  <td className="py-4 pr-4 text-zinc-400">Peak load surge capacity &amp; anti-thrashing</td>
                  <td className="py-4 pr-4 text-zinc-200">P_stab = 0.200</td>
                  <td className="py-4 pr-4 text-zinc-500">7% / 20% (35.0%)</td>
                  <td className="py-4 text-right font-bold text-rose-400">−7.00 pts</td>
                </tr>
                <tr className="bg-sky-500/[0.08] font-bold border-t border-sky-500/25">
                  <td colSpan={4} className="py-4 px-3 text-zinc-100 text-sm">
                    Scalability S-Score = round(100.00 − 20.80, 1)  (Gate = False · → 15.84 / 20.0% OP)
                  </td>
                  <td className="py-4 px-3 text-right text-sky-400 font-mono text-base">79.2 / 100</td>
                </tr>
                <tr className="bg-emerald-500/[0.1] font-bold border-t border-emerald-500/30">
                  <td colSpan={4} className="py-4 px-3 text-emerald-200 text-sm">
                    Combined Operational Performance (OP) Rollup = 8.72 + 15.84
                  </td>
                  <td className="py-4 px-3 text-right text-emerald-400 font-mono text-base">24.56 / 35.0% (70.2%)</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="rounded-2xl border border-[#F5C451]/25 bg-[#F5C451]/[0.06] p-5 flex flex-wrap items-center justify-between gap-4 text-xs">
            <div className="flex items-start gap-3 max-w-2xl">
              <Info className="h-4 w-4 text-[#F5C451] shrink-0 mt-0.5" />
              <span className="text-zinc-300 leading-relaxed">
                Resulting Maturity Tier: <strong className="text-[#F5C451] font-mono">Level 2: Developing (Reactive)</strong>.
                Parallelizing sequential N+1 calls, tuning worker concurrency, and optimizing per-request CPU efficiency lifts the service cleanly into{' '}
                <strong className="text-emerald-400 font-mono">Level 3: Resilient &amp; Tuned (≥ 70.0)</strong>.
              </span>
            </div>
            <Link
              to="/dimensions/performance"
              className="perf-pill-primary px-5 py-2 font-mono text-xs"
            >
              Verify on Live Cluster <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>
        </div>
      </div>

      {/* Step Footer */}
      <PerformanceStepFooter currentStep="pscore" />
    </PageContainer>
  );
};
