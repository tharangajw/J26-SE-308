import React, { useState, useEffect, useCallback } from 'react';
import { PageContainer } from '../components/layout/PageContainer';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  RefreshCw,
  Zap,
  ServerCrash,
  ShieldAlert,
  ShieldCheck,
  Cpu,
  Layers,
  Flame,
  Sliders
} from 'lucide-react';
import { TelemetryService } from '../services/telemetry';
import {
  AnomalyService,
  type ServiceAnomalyEvaluation,
  type AnomalyServiceHealth
} from '../services/anomaly';
import {
  PerformanceFlowHeader,
  PerformanceStepFooter
} from '../components/performace/PerformanceFlowNav';
import {
  EditorialHighlight,
  EditorialNodesDoodle,
  EditorialSparkle,
  ShellBackdropArc
} from '../components/performace/PerformanceEditorialAccents';

export const AnomalyDetectionPage: React.FC = () => {
  const [health, setHealth] = useState<AnomalyServiceHealth | null>(null);
  const [discoveredServices, setDiscoveredServices] = useState<string[]>(() =>
    TelemetryService.getCollectedServices()
  );
  const [selectedServiceId, setSelectedServiceId] = useState<string | null>(() =>
    TelemetryService.getActiveService()
  );
  const [customServices, setCustomServices] = useState<string[]>(() =>
    TelemetryService.getCollectedServices()
  );
  const [evaluation, setEvaluation] = useState<ServiceAnomalyEvaluation | null>(null);
  const [predictionHistory, setPredictionHistory] = useState<ServiceAnomalyEvaluation[]>([]);
  const [testUptimeSec, setTestUptimeSec] = useState<number>(120);
  const [isScenarioPreview, setIsScenarioPreview] = useState<boolean>(false);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [lastRefreshed, setLastRefreshed] = useState<Date | null>(null);

  const initServices = useCallback(async () => {
    setIsRefreshing(true);
    try {
      const collected = TelemetryService.getCollectedServices();
      const activeFromStore = TelemetryService.getActiveService();
      const healthData = await AnomalyService.checkHealth();
      setHealth(healthData);

      const discovery = await TelemetryService.discoverServices();
      const baseServices =
        collected.length > 0
          ? collected
          : discovery.applicationServices && discovery.applicationServices.length > 0
          ? discovery.applicationServices
          : discovery.allServices;
      const allDiscovered = Array.from(new Set([
        ...collected,
        ...customServices,
        ...(activeFromStore ? [activeFromStore] : []),
        ...baseServices
      ]));
      setDiscoveredServices(allDiscovered);

      setError(null);
      return allDiscovered;
    } catch (err: any) {
      setError(err?.message || 'Failed to connect to Anomaly Detection FastAPI Service on port 8000.');
      return [];
    } finally {
      setIsRefreshing(false);
      setIsLoading(false);
    }
  }, [customServices]);

  const evaluateSelectedService = useCallback(async (serviceId: string, uptimeOverride?: number) => {
    if (!serviceId) return;
    setIsRefreshing(true);
    try {
      const evalResult = await AnomalyService.evaluateService(serviceId, uptimeOverride);
      setIsScenarioPreview(false);

      if (uptimeOverride === undefined) {
        setTestUptimeSec(evalResult.rawMetrics.uptimeSeconds);
      }

      setEvaluation(evalResult);
      setLastRefreshed(new Date());
      setPredictionHistory((prev) => {
        const top = prev[0];
        if (
          top &&
          top.serviceId === evalResult.serviceId &&
          top.rawMetrics.cpuMillicores === evalResult.rawMetrics.cpuMillicores &&
          top.rawMetrics.memoryMB === evalResult.rawMetrics.memoryMB &&
          top.rawMetrics.uptimeSeconds === evalResult.rawMetrics.uptimeSeconds &&
          top.prediction.anomaly_score === evalResult.prediction.anomaly_score
        ) {
          return prev;
        }
        return [evalResult, ...prev.slice(0, 9)];
      });
      setError(null);
    } catch (err: any) {
      setError(err?.message || `Failed to evaluate anomaly for ${serviceId}`);
    } finally {
      setIsRefreshing(false);
    }
  }, []);

  const injectWorkloadScenario = useCallback(
    async (
      rawMetrics: {
        cpuMillicores: number;
        memoryMB: number;
        p95LatencyMs: number;
        errorCount: number;
        totalRequests?: number;
        errorRate?: number;
      },
      uptimeSec: number
    ) => {
      const targetService = selectedServiceId || discoveredServices[0];
      if (!targetService) return;
      setIsRefreshing(true);
      try {
        const profile =
          evaluation?.serviceId === targetService && evaluation?.normalizationProfile
            ? evaluation.normalizationProfile
            : await AnomalyService.resolveServiceProfile(targetService);

        const normalized = AnomalyService.normalizeRawWithProfile(
          {
            cpuMillicores: rawMetrics.cpuMillicores,
            memoryMB: rawMetrics.memoryMB,
            p95LatencyMs: rawMetrics.p95LatencyMs,
            errorRate: rawMetrics.errorRate,
            failedRequests: rawMetrics.errorCount,
            totalRequests: rawMetrics.totalRequests ?? 100,
          },
          profile
        );

        const prediction = await AnomalyService.predict({
          service_id: targetService,
          feature_vector: [
            normalized.cpuNorm,
            normalized.memoryNorm,
            normalized.latencyNorm,
            normalized.errorRate,
          ],
          pod_uptime_sec: uptimeSec,
        });

        const evalResult: ServiceAnomalyEvaluation = {
          serviceId: targetService,
          hasTelemetry: true,
          prediction,
          rawMetrics: {
            cpuMillicores: rawMetrics.cpuMillicores,
            memoryMB: rawMetrics.memoryMB,
            p95LatencyMs: rawMetrics.p95LatencyMs,
            errorCount: rawMetrics.errorCount,
            totalRequests: rawMetrics.totalRequests ?? 100,
            lokiErrorLogs: evaluation?.rawMetrics?.lokiErrorLogs ?? 0,
            uptimeSeconds: uptimeSec,
          },
          normalizedFeatures: normalized,
          normalizationProfile: profile,
          diagnostics: evaluation?.diagnostics,
          evaluatedAt: new Date().toLocaleTimeString(),
        };

        setIsScenarioPreview(true);
        setEvaluation(evalResult);
        setLastRefreshed(new Date());
        setPredictionHistory((prev) => [evalResult, ...prev.slice(0, 9)]);
        setError(null);
      } catch (err: any) {
        setError(err?.message || `Failed to run inference for ${targetService}`);
      } finally {
        setIsRefreshing(false);
      }
    },
    [selectedServiceId, discoveredServices, evaluation]
  );

  useEffect(() => {
    initServices().then((services) => {
      const activeFromStore = TelemetryService.getActiveService();
      const target = activeFromStore || selectedServiceId || services[0];
      if (target) {
        setSelectedServiceId(target);
        evaluateSelectedService(target);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!selectedServiceId || !health) return;
    const intervalId = setInterval(() => {
      evaluateSelectedService(selectedServiceId);
    }, 5 * 60_000);
    return () => clearInterval(intervalId);
  }, [selectedServiceId, health, evaluateSelectedService]);

  const handleSelectService = (sId: string) => {
    setSelectedServiceId(sId);
    TelemetryService.setActiveService(sId);
    evaluateSelectedService(sId);
  };

  const handleAddService = (serviceId: string) => {
    const trimmed = serviceId.trim();
    if (!trimmed) return;
    const next = customServices.includes(trimmed) ? customServices : [...customServices, trimmed];
    setCustomServices(next);
    setDiscoveredServices((prev) => Array.from(new Set([...prev, trimmed])));
    TelemetryService.setCollectedServices(next, trimmed);
    setSelectedServiceId(trimmed);
    evaluateSelectedService(trimmed);
  };

  const handleUptimeChange = async (val: number) => {
    setTestUptimeSec(val);
    if (isScenarioPreview && evaluation) {
      await injectWorkloadScenario(
        {
          cpuMillicores: evaluation.rawMetrics.cpuMillicores,
          memoryMB: evaluation.rawMetrics.memoryMB,
          p95LatencyMs: evaluation.rawMetrics.p95LatencyMs,
          errorCount: evaluation.rawMetrics.errorCount,
          totalRequests: evaluation.rawMetrics.totalRequests,
          errorRate: evaluation.normalizedFeatures.errorRate,
        },
        val
      );
    } else if (selectedServiceId) {
      await evaluateSelectedService(selectedServiceId, val);
    }
  };

  if (isLoading && !health) {
    return (
      <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
        <PerformanceFlowHeader currentStep="anomaly" />
        <div className="flex h-96 flex-col items-center justify-center space-y-4 perf-card p-10 text-center">
          <RefreshCw className="h-8 w-8 animate-spin text-[#60A5FA]" />
          <h2 className="font-serif-editorial text-xl font-medium text-zinc-100">Connecting to Anomaly Detection Engine...</h2>
          <p className="max-w-md text-sm text-zinc-400 leading-relaxed">
            Checking FastAPI service on port 8000 and pulling cluster metrics.
          </p>
        </div>
        <PerformanceStepFooter currentStep="anomaly" />
      </PageContainer>
    );
  }

  if (error && !health) {
    return (
      <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
        <PerformanceFlowHeader currentStep="anomaly" />
        <div className="flex flex-col items-center justify-center rounded-[28px] border border-rose-500/25 bg-rose-500/[0.05] p-14 text-center">
          <ServerCrash className="h-12 w-12 text-rose-400" />
          <h3 className="mt-5 font-serif-editorial text-2xl font-semibold text-rose-200">FastAPI Anomaly Service Offline (Port 8000)</h3>
          <p className="mt-2.5 max-w-lg text-sm text-zinc-400 leading-relaxed">
            {error || 'Unable to connect to the Isolation Forest model on http://localhost:8000.'}
          </p>
          <div className="mt-7 perf-inner-tile px-5 py-4 text-left font-mono text-xs text-zinc-400">
            <p className="font-semibold text-zinc-200">To start the anomaly detection backend container:</p>
            <p className="mt-1.5 text-emerald-400">docker start pscore-performance-engine</p>
          </div>
          <button
            type="button"
            onClick={() => initServices()}
            disabled={isRefreshing}
            className="mt-7 perf-pill-primary px-6 py-2.5 text-xs"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
            Refresh Now
          </button>
        </div>
        <PerformanceStepFooter currentStep="anomaly" />
      </PageContainer>
    );
  }

  const isPrefiltered = evaluation?.prediction?.prefiltered;
  const isAnomaly = evaluation?.prediction?.is_anomaly;
  const score = evaluation?.prediction?.anomaly_score ?? 0;

  const getScoreColor = () => {
    if (isPrefiltered) return 'text-[#60A5FA]';
    if (score >= 0.5) return 'text-rose-400';
    if (score >= 0.25) return 'text-[#F5C451]';
    return 'text-emerald-400';
  };

  return (
    <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
      {/* Unified Pipeline Flow Header */}
      <PerformanceFlowHeader
        currentStep="anomaly"
        services={discoveredServices}
        selectedService={selectedServiceId}
        onSelectService={handleSelectService}
        onAddService={handleAddService}
      />

      {/* Editorial Hero Shell */}
      <section className="perf-shell p-7 sm:p-10 lg:p-12 space-y-6">
        <ShellBackdropArc />

        <div className="relative z-10 flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="perf-eyebrow">ML Anomaly Detection · 3% OP (20% of P-Score)</span>
            <EditorialNodesDoodle />
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-[11px] font-medium text-emerald-300">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
              Detector Online
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 px-3 py-1 text-[11px] font-medium text-sky-300">
              {health?.model_source?.startsWith('deathstarbench') || (health?.trained_samples_count ?? 0) > 0
                ? `${
                    health?.causal_rolling_promoted || health?.model_source?.includes('causal_rolling')
                      ? 'DeathStarBench Causal Rolling'
                      : 'DeathStarBench Trained'
                  } (${(health?.trained_samples_count ?? 0).toLocaleString()} samples)`
                : 'AI Model Ready'}
            </span>
            {health?.benchmark_summary?.precision !== undefined && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-violet-500/30 bg-violet-500/10 px-3 py-1 font-mono text-[11px] text-violet-300">
                P: {(health.benchmark_summary.precision * 100).toFixed(1)}% · AUC:{' '}
                {(health.benchmark_summary.rocAuc ?? 0).toFixed(2)}
                {health.benchmark_summary.falsePositiveReductionPercent !== undefined && (
                  <>
                    {' '}
                    · FPR: -{health.benchmark_summary.falsePositiveReductionPercent.toFixed(2)}%
                    {health.benchmark_summary.canonicalFalsePositiveReductionPercent !== undefined &&
                      ` (canonical -${health.benchmark_summary.canonicalFalsePositiveReductionPercent.toFixed(2)}%)`}
                  </>
                )}
              </span>
            )}
          </div>

          <div className="flex items-center gap-3">
            {lastRefreshed && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-white/[0.03] px-3.5 py-1.5 font-mono text-xs text-zinc-400">
                <Clock className="h-3.5 w-3.5 text-zinc-500" />
                {lastRefreshed.toLocaleTimeString()}
              </span>
            )}
            <button
              type="button"
              onClick={() => {
                if (selectedServiceId) evaluateSelectedService(selectedServiceId);
              }}
              disabled={isRefreshing}
              className="perf-pill-primary px-5 py-2 text-xs"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
              Evaluate Live
            </button>
          </div>
        </div>

        <div className="relative z-10 space-y-3 max-w-2xl">
          <h1 className="text-3xl sm:text-4xl lg:text-[42px] font-medium tracking-[-0.03em] leading-[1.15] text-zinc-100">
            Unusual{' '}
            <EditorialHighlight accent="amber" underline="wave">
              activity
            </EditorialHighlight>{' '}
            &amp; ML{' '}
            <EditorialHighlight accent="blue" underline="none">
              detection
            </EditorialHighlight>
            .
          </h1>
          <p className="text-[15px] leading-[1.7] text-zinc-400">
            Automatically spots sudden spikes in CPU, memory, response time, or errors, while ignoring normal warm-up activity during the first 90 seconds after a service starts.
          </p>
        </div>
      </section>

      {evaluation && (
        <>
          {/* 4 Spacious KPI Cards */}
          <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
            <div className="perf-card perf-card-lift p-6 space-y-4">
              <div className="flex items-center justify-between text-zinc-500">
                <span className="perf-eyebrow">Detection Status</span>
                {isPrefiltered ? (
                  <ShieldCheck className="h-4 w-4 text-sky-400" />
                ) : isAnomaly ? (
                  <ShieldAlert className="h-4 w-4 text-rose-400" />
                ) : (
                  <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                )}
              </div>
              <div>
                {isPrefiltered ? (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/35 bg-sky-500/12 px-3.5 py-1 text-xs font-semibold text-sky-300">
                    PREFILTERED (STARTUP)
                  </span>
                ) : isAnomaly ? (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/35 bg-rose-500/12 px-3.5 py-1 text-xs font-semibold text-rose-300 animate-pulse">
                    ANOMALY DETECTED
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/12 px-3.5 py-1 text-xs font-semibold text-emerald-300">
                    NORMAL OPERATION
                  </span>
                )}
              </div>
              <p className="text-xs text-zinc-400 font-mono truncate">
                {evaluation.prediction.reason}
              </p>
            </div>

            <div className="perf-card perf-card-lift p-6 space-y-4">
              <div className="flex items-center justify-between text-zinc-500">
                <span className="perf-eyebrow">ML Penalty · 20%</span>
                <Flame className={`h-4 w-4 ${getScoreColor()}`} />
              </div>
              <div className="flex items-baseline gap-1.5">
                <span className={`text-3xl font-bold tracking-tight font-mono ${getScoreColor()}`}>
                  {score.toFixed(3)}
                </span>
                <span className="text-sm font-mono text-zinc-500">/ 1.000</span>
              </div>
              <p className="text-xs text-zinc-400 leading-relaxed">
                {score >= 0.5 ? 'Severe deviation from cluster baseline' : score >= 0.25 ? 'Moderate workload drift' : 'Within normal bounds'}
              </p>
            </div>

            <div className="perf-card perf-card-lift p-6 space-y-4">
              <div className="flex items-center justify-between text-zinc-500">
                <span className="perf-eyebrow">Cao &amp; Long Filter</span>
                <Clock className="h-4 w-4 text-[#60A5FA]" />
              </div>
              <div className="flex items-baseline gap-2">
                <span className="text-3xl font-bold tracking-tight text-zinc-100 font-mono">
                  {evaluation.rawMetrics.uptimeSeconds}s
                </span>
                <span className="text-xs font-mono text-zinc-500">(90s limit)</span>
              </div>
              <p className="text-xs text-zinc-400 leading-relaxed">
                {evaluation.rawMetrics.uptimeSeconds < 90
                  ? `Startup spike suppressed (${health?.benchmark_summary?.coldStartFilterAccuracyPercent ?? 100}% filter accuracy${
                      health?.benchmark_summary?.falsePositiveReductionPercent !== undefined
                        ? ` · -${health.benchmark_summary.falsePositiveReductionPercent.toFixed(2)}% FPR`
                        : ''
                    })`
                  : `Evaluated past 90s warmup window${
                      health?.benchmark_summary?.falsePositiveReductionPercent !== undefined
                        ? ` (Benchmark FPR: -${health.benchmark_summary.falsePositiveReductionPercent.toFixed(2)}% causal${
                            health.benchmark_summary.canonicalFalsePositiveReductionPercent !== undefined
                              ? ` / -${health.benchmark_summary.canonicalFalsePositiveReductionPercent.toFixed(2)}% canonical`
                              : ''
                          })`
                        : ''
                    }`}
              </p>
            </div>

            <div className="perf-card perf-card-lift p-6 space-y-4">
              <div className="flex items-center justify-between text-zinc-500">
                <span className="perf-eyebrow">Decision Function</span>
                <Activity className="h-4 w-4 text-[#FB923C]" />
              </div>
              <div className="flex items-baseline gap-1.5">
                <span className="text-3xl font-bold tracking-tight text-zinc-100 font-mono">
                  {evaluation.prediction.decision_function_score.toFixed(4)}
                </span>
              </div>
              <p className="text-xs text-zinc-400 leading-relaxed">
                Negative score denotes Isolation Forest outlier
              </p>
            </div>
          </div>

          {/* 4-Dimensional Feature Vector Breakdown */}
          <div className="perf-card p-6 sm:p-8 space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] pb-5">
              <div className="space-y-1">
                <span className="perf-eyebrow">Model Feature Space</span>
                <h2 className="text-xl font-medium flex items-center gap-2.5 text-zinc-100">
                  <Layers className="h-5 w-5 text-[#60A5FA]" />
                  <span>
                    4-Dimensional Normalized{' '}
                    <span className="font-serif-editorial font-semibold text-[#60A5FA]">Feature Vector</span>
                  </span>
                </h2>
              </div>
              <div className="flex items-center gap-2.5">
                <span className="rounded-full border border-white/[0.09] bg-white/[0.03] px-3.5 py-1 font-mono text-xs text-zinc-300">
                  Target: {evaluation.serviceId}
                </span>
                <EditorialSparkle className="h-4 w-4" />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-4">
              <div className="perf-inner-tile p-5 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="flex items-center gap-2 font-medium text-zinc-200">
                    <Cpu className="h-4 w-4 text-[#FB923C]" /> CPU Utilization
                  </span>
                  <span className="font-mono text-[#FB923C] font-bold">
                    {evaluation.normalizedFeatures.cpuNorm.toFixed(3)}
                  </span>
                </div>
                <div className="h-2 w-full rounded-full bg-white/[0.06] overflow-hidden">
                  <div
                    className="h-full bg-[#FB923C] transition-all duration-500 rounded-full"
                    style={{ width: `${evaluation.normalizedFeatures.cpuNorm * 100}%` }}
                  />
                </div>
                <p className="text-xs font-mono text-zinc-500">
                  Raw: {evaluation.rawMetrics.cpuMillicores}m / {evaluation.normalizationProfile.cpuLimitMillicores}m limit
                </p>
              </div>

              <div className="perf-inner-tile p-5 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="flex items-center gap-2 font-medium text-zinc-200">
                    <Layers className="h-4 w-4 text-[#60A5FA]" /> Memory Footprint
                  </span>
                  <span className="font-mono text-[#60A5FA] font-bold">
                    {evaluation.normalizedFeatures.memoryNorm.toFixed(3)}
                  </span>
                </div>
                <div className="h-2 w-full rounded-full bg-white/[0.06] overflow-hidden">
                  <div
                    className="h-full bg-[#60A5FA] transition-all duration-500 rounded-full"
                    style={{ width: `${evaluation.normalizedFeatures.memoryNorm * 100}%` }}
                  />
                </div>
                <p className="text-xs font-mono text-zinc-500">
                  Raw: {evaluation.rawMetrics.memoryMB} MB / {evaluation.normalizationProfile.memoryLimitMB} MB limit
                </p>
              </div>

              <div className="perf-inner-tile p-5 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="flex items-center gap-2 font-medium text-zinc-200">
                    <Zap className="h-4 w-4 text-[#F5C451]" /> P95 Latency
                  </span>
                  <span className="font-mono text-[#F5C451] font-bold">
                    {evaluation.normalizedFeatures.latencyNorm.toFixed(3)}
                  </span>
                </div>
                <div className="h-2 w-full rounded-full bg-white/[0.06] overflow-hidden">
                  <div
                    className="h-full bg-[#F5C451] transition-all duration-500 rounded-full"
                    style={{ width: `${evaluation.normalizedFeatures.latencyNorm * 100}%` }}
                  />
                </div>
                <p className="text-xs font-mono text-zinc-500">
                  Raw: {evaluation.rawMetrics.p95LatencyMs.toFixed(1)} ms / {evaluation.normalizationProfile.latencySloMs} ms SLO
                </p>
              </div>

              <div className="perf-inner-tile p-5 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="flex items-center gap-2 font-medium text-zinc-200">
                    <AlertTriangle className="h-4 w-4 text-rose-400" /> HTTP Error Rate
                  </span>
                  <span className="font-mono text-rose-400 font-bold">
                    {evaluation.normalizedFeatures.errorRate.toFixed(3)}
                  </span>
                </div>
                <div className="h-2 w-full rounded-full bg-white/[0.06] overflow-hidden">
                  <div
                    className="h-full bg-rose-400 transition-all duration-500 rounded-full"
                    style={{ width: `${evaluation.normalizedFeatures.errorRate * 100}%` }}
                  />
                </div>
                <p className="text-xs font-mono text-zinc-500">
                  HTTP 5xx: {(evaluation.normalizedFeatures.errorRate * 100).toFixed(2)}% ({evaluation.rawMetrics.errorCount} failed reqs)
                  {(evaluation.rawMetrics.lokiErrorLogs ?? 0) > 0 &&
                    ` · Loki logs (diag): ${evaluation.rawMetrics.lokiErrorLogs}`}
                </p>
              </div>
            </div>

            {evaluation.prediction.feature_attributions && (
              <div className="rounded-[20px] border border-[#FB923C]/25 bg-[#FB923C]/[0.05] p-5 sm:p-6 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <span className="text-xs font-semibold uppercase tracking-[0.14em] text-[#FB923C] flex items-center gap-2">
                    <Zap className="h-4 w-4" /> Explainable AI (XAI) — Isolation Forest Feature Attribution
                  </span>
                  <span className="rounded-full bg-[#0B0F17] border border-white/[0.1] px-3.5 py-1 font-mono text-xs text-zinc-200">
                    Dominant Driver:{' '}
                    <strong className="text-[#F5C451]">
                      {evaluation.prediction.feature_attributions.dominantDriver}
                    </strong>
                  </span>
                </div>

                <div className="h-3 w-full rounded-full bg-white/[0.06] overflow-hidden flex gap-0.5">
                  <div
                    className="bg-emerald-400 transition-all duration-500 rounded-l-full"
                    style={{ width: `${evaluation.prediction.feature_attributions.cpuPercent}%` }}
                    title={`CPU: ${evaluation.prediction.feature_attributions.cpuPercent}%`}
                  />
                  <div
                    className="bg-[#60A5FA] transition-all duration-500"
                    style={{ width: `${evaluation.prediction.feature_attributions.memoryPercent}%` }}
                    title={`Memory: ${evaluation.prediction.feature_attributions.memoryPercent}%`}
                  />
                  <div
                    className="bg-[#F5C451] transition-all duration-500"
                    style={{ width: `${evaluation.prediction.feature_attributions.latencyPercent}%` }}
                    title={`Latency: ${evaluation.prediction.feature_attributions.latencyPercent}%`}
                  />
                  <div
                    className="bg-rose-400 transition-all duration-500 rounded-r-full"
                    style={{ width: `${evaluation.prediction.feature_attributions.errorPercent}%` }}
                    title={`Errors: ${evaluation.prediction.feature_attributions.errorPercent}%`}
                  />
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-mono">
                  <div className="perf-inner-tile flex items-center justify-between px-3.5 py-2.5">
                    <span className="text-emerald-400">CPU</span>
                    <span className="font-bold text-zinc-100">
                      {evaluation.prediction.feature_attributions.cpuPercent}%
                    </span>
                  </div>
                  <div className="perf-inner-tile flex items-center justify-between px-3.5 py-2.5">
                    <span className="text-[#60A5FA]">RAM</span>
                    <span className="font-bold text-zinc-100">
                      {evaluation.prediction.feature_attributions.memoryPercent}%
                    </span>
                  </div>
                  <div className="perf-inner-tile flex items-center justify-between px-3.5 py-2.5">
                    <span className="text-[#F5C451]">P95 Latency</span>
                    <span className="font-bold text-zinc-100">
                      {evaluation.prediction.feature_attributions.latencyPercent}%
                    </span>
                  </div>
                  <div className="perf-inner-tile flex items-center justify-between px-3.5 py-2.5">
                    <span className="text-rose-400">Error Rate</span>
                    <span className="font-bold text-zinc-100">
                      {evaluation.prediction.feature_attributions.errorPercent}%
                    </span>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* Interactive Cao & Long 90s Rule Tester */}
          <section className="perf-shell p-6 sm:p-8 space-y-6">
            <ShellBackdropArc />

            <div className="relative z-10 flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.07] pb-5">
              <div className="space-y-1">
                <span className="perf-eyebrow">Interactive Warmup Simulator</span>
                <h2 className="text-xl font-medium flex items-center gap-2.5 text-zinc-100">
                  <Sliders className="h-5 w-5 text-[#60A5FA]" />
                  <span>
                    Cao &amp; Long 90s{' '}
                    <span className="font-serif-editorial font-semibold text-[#60A5FA]">Startup Exclusion</span>{' '}
                    Window
                  </span>
                </h2>
              </div>
              <span className="rounded-full border border-[#F5C451]/40 bg-[#F5C451]/12 px-4 py-1.5 text-xs font-mono font-bold text-[#F5C451]">
                Uptime: {testUptimeSec}s
              </span>
            </div>

            <div className="relative z-10 space-y-5">
              <p className="text-sm text-zinc-400 leading-relaxed max-w-3xl">
                Move the slider to simulate pod startup noise. If uptime is below 90 seconds (0s–90s), the pre-filter automatically excludes transient startup spikes from triggering false alarms.
              </p>

              <div className="perf-inner-tile p-5 space-y-4">
                <div className="flex items-center gap-4">
                  <span className="text-xs font-mono text-zinc-500 shrink-0">0s (Startup)</span>
                  <input
                    type="range"
                    min={10}
                    max={300}
                    step={5}
                    value={testUptimeSec}
                    onChange={(e) => handleUptimeChange(Number(e.target.value))}
                    className="w-full accent-[#60A5FA] cursor-pointer"
                  />
                  <span className="text-xs font-mono text-zinc-500 shrink-0">300s (Warmed Up)</span>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs pt-2 border-t border-white/[0.06]">
                  <span className="font-medium text-zinc-400">Active Filter Mode</span>
                  <span className={`font-mono font-semibold ${testUptimeSec < 90 ? 'text-[#60A5FA]' : 'text-emerald-400'}`}>
                    {testUptimeSec < 90 ? 'ACTIVE PRE-FILTER (Startup artifact suppressed)' : 'EXCLUSION WINDOW EXPIRED (Evaluated by Isolation Forest)'}
                  </span>
                </div>
              </div>

              <div className="pt-2 flex flex-wrap items-center justify-between gap-4">
                <span className="text-xs font-semibold text-zinc-300">
                  Test Real FastAPI :8000 Inference Scenarios:
                </span>
                <div className="flex flex-wrap items-center gap-2.5">
                  <button
                    type="button"
                    disabled={isRefreshing}
                    onClick={() =>
                      injectWorkloadScenario(
                        { cpuMillicores: 185, memoryMB: 128, p95LatencyMs: 24.5, errorCount: 0, errorRate: 0.0 },
                        testUptimeSec
                      )
                    }
                    className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/12 px-4 py-2 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50 transition-colors"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Normal Baseline
                  </button>
                  <button
                    type="button"
                    disabled={isRefreshing}
                    onClick={() =>
                      injectWorkloadScenario(
                        { cpuMillicores: 950, memoryMB: 465, p95LatencyMs: 175.0, errorCount: 5, errorRate: 0.05 },
                        testUptimeSec
                      )
                    }
                    className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/35 bg-rose-500/12 px-4 py-2 text-xs font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 transition-colors"
                  >
                    <Flame className="h-3.5 w-3.5" />
                    Inject CPU &amp; RAM Spike
                  </button>
                  <button
                    type="button"
                    disabled={isRefreshing}
                    onClick={() =>
                      injectWorkloadScenario(
                        { cpuMillicores: 880, memoryMB: 410, p95LatencyMs: 195.0, errorCount: 25, errorRate: 0.25 },
                        testUptimeSec
                      )
                    }
                    className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-amber-500/12 px-4 py-2 text-xs font-medium text-amber-300 hover:bg-amber-500/20 disabled:opacity-50 transition-colors"
                  >
                    <AlertTriangle className="h-3.5 w-3.5" />
                    Inject Latency &amp; Error Storm
                  </button>
                </div>
              </div>
            </div>
          </section>

          {/* Live Prediction Stream Log */}
          <div className="perf-card overflow-hidden">
            <div className="border-b border-white/[0.07] px-6 py-5 sm:px-8 space-y-1">
              <span className="perf-eyebrow">Inference Telemetry</span>
              <h2 className="text-lg font-medium text-zinc-100">
                Live Anomaly Inference Stream Log
              </h2>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs font-mono">
                <thead className="bg-white/[0.02] text-zinc-500 border-b border-white/[0.07] uppercase tracking-wider text-[11px]">
                  <tr>
                    <th className="px-6 py-4 font-medium">Time</th>
                    <th className="px-6 py-4 font-medium">Service</th>
                    <th className="px-6 py-4 font-medium">Uptime</th>
                    <th className="px-6 py-4 font-medium">Anomaly Score</th>
                    <th className="px-6 py-4 font-medium">Decision Score</th>
                    <th className="px-6 py-4 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05] text-zinc-300">
                  {predictionHistory.map((h, i) => (
                    <tr key={`log-${i}`} className="hover:bg-white/[0.025] transition-colors">
                      <td className="px-6 py-4 text-zinc-500">{h.evaluatedAt}</td>
                      <td className="px-6 py-4 font-semibold text-zinc-100">{h.serviceId}</td>
                      <td className="px-6 py-4">{h.rawMetrics.uptimeSeconds}s</td>
                      <td className="px-6 py-4 font-bold text-zinc-100">
                        {h.prediction.anomaly_score.toFixed(3)}
                      </td>
                      <td className="px-6 py-4">{h.prediction.decision_function_score.toFixed(4)}</td>
                      <td className="px-6 py-4">
                        {h.prediction.prefiltered ? (
                          <span className="rounded-full border border-sky-500/30 bg-sky-500/12 text-sky-300 px-3 py-0.5 text-[10px] font-semibold">
                            PREFILTERED
                          </span>
                        ) : h.prediction.is_anomaly ? (
                          <span className="rounded-full border border-rose-500/30 bg-rose-500/12 text-rose-300 px-3 py-0.5 text-[10px] font-semibold">
                            ANOMALY
                          </span>
                        ) : (
                          <span className="rounded-full border border-emerald-500/30 bg-emerald-500/12 text-emerald-300 px-3 py-0.5 text-[10px] font-semibold">
                            NORMAL
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {/* Bottom Step Navigation Footer */}
      <PerformanceStepFooter currentStep="anomaly" />
    </PageContainer>
  );
};
