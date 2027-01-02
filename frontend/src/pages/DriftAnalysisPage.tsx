import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { PageContainer } from '../components/layout/PageContainer';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  GitBranch,
  GitCommitHorizontal,
  GitPullRequest,
  History,
  RefreshCw,
  Server,
  TrendingDown,
  TrendingUp,
  Zap,
  Info,
  ServerCrash
} from 'lucide-react';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ReferenceLine
} from 'recharts';
import { TelemetryService } from '../services/telemetry';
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
import { DeploymentHistoryModal } from '../components/performace/DeploymentHistoryModal';

interface HistoricalDeployment {
  version: string;
  evaluatedAt: string;
  p95LatencyMs: number;
  timestampMs?: number;
  commitSha?: string;
  prNumber?: number;
  branch?: string;
  author?: string;
  repository?: string;
  deploymentSource?: 'github-webhook' | 'docker' | 'daily-rollup' | 'legacy-snapshot' | 'manual';
  recordType?: 'DEPLOYMENT' | 'ROLLUP' | 'SNAPSHOT';
}

function isCodeDeploymentRecord(h: HistoricalDeployment): boolean {
  const v = (h.version || '').trim();
  if (v.toLowerCase().startsWith('live')) return false;
  if (h.recordType === 'DEPLOYMENT') {
    if (v.startsWith('Snapshot #') || v.startsWith('Daily Rollup') || v === 'Container Deploy Baseline') {
      return false;
    }
    return true;
  }
  if (h.deploymentSource === 'github-webhook' || h.deploymentSource === 'manual') {
    return true;
  }
  if (h.prNumber !== undefined || Boolean(h.commitSha)) {
    return true;
  }
  return v.startsWith('PR #') || v.startsWith('Commit ') || v.startsWith('Deployment ');
}

function parseDeploymentTimestamp(h: { timestampMs?: number; evaluatedAt: string }): number {
  if (h.timestampMs && Number.isFinite(h.timestampMs)) return h.timestampMs;
  if (!h.evaluatedAt) return 0;
  const parsed = Date.parse(h.evaluatedAt.replace(' ', 'T'));
  return Number.isFinite(parsed) ? parsed : 0;
}

interface PredictedDeployment {
  version: string;
  evaluatedAt: string;
  predictedP95Ms: number;
  lowerBoundMs: number;
  upperBoundMs: number;
}

interface DriftForecast {
  trendSlopeMsPerRelease: number;
  trendDirection: 'DEGRADING_RAPIDLY' | 'DEGRADING_STEADY' | 'STABLE' | 'IMPROVING';
  predictedDeployments: PredictedDeployment[];
  estimatedDeploymentsToSLABreach: number | null;
  predictedNextDriftScore: number;
  proactiveWarning: string;
}

interface ServiceDriftAnalysis {
  serviceId: string;
  liveP95LatencyMs: number;
  historicalBaselineMs: number;
  latencyDeltaMs: number;
  driftRatio: number;
  driftScore: number;
  driftLevel: 'NO_DRIFT' | 'SLIGHT_DRIFT' | 'MODERATE_DRIFT' | 'CRITICAL_DRIFT' | 'NO_DATA';
  hasTelemetry?: boolean;
  historicalDeployments: HistoricalDeployment[];
  recommendation: string;
  forecast?: DriftForecast;
}

interface TelemetryPhase3Response {
  pipeline: string;
  requestedServices: string[];
  evaluatedAt: number;
  historicalDriftAnalysis: ServiceDriftAnalysis[];
}

interface DiscoveredServicesState {
  prometheusJobs: string[];
  jaegerServices: string[];
  applicationServices: string[];
  infrastructureServices: string[];
  allServices: string[];
}

const LEGACY_DRIFT_CACHE_KEY = 'pscore_drift_cached_data';

export const DriftAnalysisPage: React.FC = () => {
  const [data, setData] = useState<TelemetryPhase3Response | null>(null);
  const [discovered, setDiscovered] = useState<DiscoveredServicesState | null>(null);
  const [customServices, setCustomServices] = useState<string[]>(() =>
    TelemetryService.getCollectedServices()
  );
  const [selectedServiceId, setSelectedServiceId] = useState<string>(() => {
    return TelemetryService.getActiveService() || '';
  });
  const selectedServiceRef = useRef<string>(selectedServiceId);
  selectedServiceRef.current = selectedServiceId;

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [lastRefreshed, setLastRefreshed] = useState<Date | null>(null);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [isHistoryOpen, setIsHistoryOpen] = useState<boolean>(false);
  const [codeDeployments, setCodeDeployments] = useState<HistoricalDeployment[]>([]);

  useEffect(() => {
    // Clear any previously cached hardcoded preset data
    try {
      sessionStorage.removeItem(LEGACY_DRIFT_CACHE_KEY);
      localStorage.removeItem(LEGACY_DRIFT_CACHE_KEY);
    } catch {}
  }, []);

  const fetchTelemetry = useCallback(async (serviceToSelect?: string) => {
    setIsRefreshing(true);
    try {
      const collected = TelemetryService.getCollectedServices();
      const activeFromStore =
        serviceToSelect || selectedServiceRef.current || TelemetryService.getActiveService() || '';

      const discoveredResult = await TelemetryService.discoverServices().catch(() => null);
      if (discoveredResult) {
        setDiscovered(discoveredResult);
      }

      const discoveredAppPool =
        discoveredResult?.applicationServices && discoveredResult.applicationServices.length > 0
          ? discoveredResult.applicationServices
          : discoveredResult?.allServices || [];

      const candidateServices = Array.from(new Set([
        ...(activeFromStore ? [activeFromStore] : []),
        ...collected,
        ...customServices,
        ...discoveredAppPool,
      ])).filter(Boolean);

      const querySuffix =
        candidateServices.length > 0
          ? `?services=${encodeURIComponent(candidateServices.join(','))}`
          : '';

      let response: Response;
      try {
        response = await fetch(`/api/telemetry/phase3${querySuffix}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
      } catch {
        response = await fetch(`http://localhost:8787/api/telemetry/phase3${querySuffix}`);
      }

      if (!response.ok) {
        throw new Error(`Telemetry Collector returned HTTP ${response.status}`);
      }

      const json: TelemetryPhase3Response = await response.json();
      setData({
        pipeline: json?.pipeline || 'Phase 3: Core Signal Sub-Modules (Drift Analysis & Fan-Out Engine)',
        requestedServices: Array.isArray(json?.requestedServices) ? json.requestedServices : [],
        evaluatedAt: json?.evaluatedAt || Date.now(),
        historicalDriftAnalysis: Array.isArray(json?.historicalDriftAnalysis)
          ? json.historicalDriftAnalysis
          : [],
      });

      const returnedIds = (json?.historicalDriftAnalysis || []).map((s) => s.serviceId);
      const nextService =
        serviceToSelect ||
        (activeFromStore && (returnedIds.includes(activeFromStore) || candidateServices.includes(activeFromStore))
          ? activeFromStore
          : returnedIds[0] || discoveredAppPool[0] || '');

      if (nextService) {
        setSelectedServiceId(nextService);
        TelemetryService.setActiveService(nextService);
      }

      setLastRefreshed(new Date());
      setError(null);
    } catch (err: any) {
      setError(
        err?.message ||
          'Unable to reach Telemetry Collector (:8787) to evaluate live latency drift.'
      );
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, [customServices]);

  const availableServices = useMemo(() => {
    const discoveredPool =
      discovered?.applicationServices && discovered.applicationServices.length > 0
        ? discovered.applicationServices
        : discovered?.allServices || [];
    const returnedIds = (data?.historicalDriftAnalysis || []).map((s) => s.serviceId);
    return Array.from(
      new Set([
        ...returnedIds,
        ...discoveredPool,
        ...TelemetryService.getCollectedServices(),
        ...customServices,
        ...(selectedServiceId ? [selectedServiceId] : []),
      ])
    ).filter(Boolean);
  }, [data, discovered, customServices, selectedServiceId]);

  const handleSelectService = useCallback(
    (serviceId: string) => {
      const trimmed = serviceId.trim();
      if (!trimmed) return;
      setSelectedServiceId(trimmed);
      TelemetryService.setActiveService(trimmed);
      const alreadyLoaded = (data?.historicalDriftAnalysis || []).some(
        (s) => s.serviceId === trimmed
      );
      if (!alreadyLoaded) {
        fetchTelemetry(trimmed);
      }
    },
    [data, fetchTelemetry]
  );

  const handleAddService = useCallback(
    (serviceId: string) => {
      const trimmed = serviceId.trim();
      if (!trimmed) return;
      const next = customServices.includes(trimmed)
        ? customServices
        : [...customServices, trimmed];
      setCustomServices(next);
      TelemetryService.setCollectedServices(next, trimmed);
      setSelectedServiceId(trimmed);
      fetchTelemetry(trimmed);
    },
    [customServices, fetchTelemetry]
  );

  const fetchCodeDeployments = useCallback(async (serviceId: string) => {
    if (!serviceId) {
      setCodeDeployments([]);
      return;
    }
    const params = new URLSearchParams({
      service: serviceId,
      type: 'DEPLOYMENT',
      limit: '100',
    });
    try {
      let res: Response;
      try {
        res = await fetch(`/api/telemetry/drift/history?${params.toString()}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
      } catch {
        res = await fetch(`http://localhost:8787/api/telemetry/drift/history?${params.toString()}`);
      }
      if (!res.ok) return;
      const json = await res.json();
      if (json && Array.isArray(json.records)) {
        setCodeDeployments(
          json.records.filter((r: HistoricalDeployment) => isCodeDeploymentRecord(r))
        );
      }
    } catch {
      // Non-fatal: drift history endpoint may be offline
    }
  }, []);

  useEffect(() => {
    fetchTelemetry();
    const interval = setInterval(() => fetchTelemetry(), 24 * 60 * 60_000);
    return () => clearInterval(interval);
  }, [fetchTelemetry]);

  useEffect(() => {
    if (!selectedServiceId) {
      setCodeDeployments([]);
      return;
    }
    fetchCodeDeployments(selectedServiceId);
  }, [selectedServiceId, fetchCodeDeployments]);

  const currentServiceAnalysis = useMemo(() => {
    if (!selectedServiceId) return null;
    const found = data?.historicalDriftAnalysis?.find((s) => s.serviceId === selectedServiceId);
    if (found) return found;
    return {
      serviceId: selectedServiceId,
      hasTelemetry: false,
      liveP95LatencyMs: 0,
      historicalBaselineMs: 0,
      latencyDeltaMs: 0,
      driftRatio: 0,
      driftScore: 0,
      driftLevel: 'NO_DATA' as const,
      historicalDeployments: [],
      recommendation: `No active telemetry metrics, container logs, or traces found for '${selectedServiceId}'. This service is not running in the cluster.`,
    };
  }, [data, selectedServiceId]);

  const mergedHistoricalRecords = useMemo(() => {
    if (!currentServiceAnalysis) return [];
    const baseHistory = (currentServiceAnalysis.historicalDeployments || []).filter(
      (h) => !h.version.toLowerCase().startsWith('live')
    );

    const map = new Map<string, HistoricalDeployment>();
    const addEntry = (entry: HistoricalDeployment) => {
      const key = `${entry.version}|${entry.evaluatedAt}`;
      const existing = map.get(key);
      if (!existing || (isCodeDeploymentRecord(entry) && !isCodeDeploymentRecord(existing))) {
        map.set(key, entry);
      }
    };

    for (const h of baseHistory) addEntry(h);
    for (const d of codeDeployments) addEntry(d);

    return Array.from(map.values()).sort(
      (a, b) => parseDeploymentTimestamp(a) - parseDeploymentTimestamp(b)
    );
  }, [currentServiceAnalysis, codeDeployments]);

  const chartData = useMemo(() => {
    if (!currentServiceAnalysis) return [];

    const baseline = currentServiceAnalysis.historicalBaselineMs;
    const forecast = currentServiceAnalysis.forecast?.predictedDeployments || [];

    const historicalPoints = mergedHistoricalRecords.map((h, idx) => {
      const isCodeDeploy = isCodeDeploymentRecord(h);
      return {
        pointId: `hist-${idx}-${h.version}`,
        release: h.version,
        date: h.evaluatedAt,
        actualLatency: h.p95LatencyMs,
        codeDeploymentLatency: isCodeDeploy ? h.p95LatencyMs : (null as number | null),
        forecastLatency: null as number | null,
        baseline,
        type: isCodeDeploy ? 'Code Deployment' : 'Historical',
        isCodeDeployment: isCodeDeploy,
        commitSha: h.commitSha,
        prNumber: h.prNumber,
        branch: h.branch,
        author: h.author,
        deploymentSource: h.deploymentSource,
      };
    });

    const livePoint = {
      pointId: 'live-active',
      release: 'Live Active',
      date: 'Current',
      actualLatency: currentServiceAnalysis.liveP95LatencyMs,
      codeDeploymentLatency: null as number | null,
      forecastLatency: currentServiceAnalysis.liveP95LatencyMs,
      baseline,
      type: 'Live Active',
      isCodeDeployment: false,
      commitSha: undefined as string | undefined,
      prNumber: undefined as number | undefined,
      branch: undefined as string | undefined,
      author: undefined as string | undefined,
      deploymentSource: undefined as HistoricalDeployment['deploymentSource'],
    };

    const futurePoints = forecast.map((f, idx) => ({
      pointId: `forecast-${idx}-${f.version}`,
      release: f.version.replace(' (Forecast)', ''),
      date: f.evaluatedAt,
      actualLatency: null as number | null,
      codeDeploymentLatency: null as number | null,
      forecastLatency: f.predictedP95Ms,
      baseline,
      type: 'Forecast',
      isCodeDeployment: false,
      commitSha: undefined as string | undefined,
      prNumber: undefined as number | undefined,
      branch: undefined as string | undefined,
      author: undefined as string | undefined,
      deploymentSource: undefined as HistoricalDeployment['deploymentSource'],
    }));

    return [...historicalPoints, livePoint, ...futurePoints];
  }, [currentServiceAnalysis, mergedHistoricalRecords]);

  const codeDeploymentPoints = useMemo(
    () => chartData.filter((pt) => pt.isCodeDeployment),
    [chartData]
  );

  const pointLabelMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const pt of chartData) {
      m.set(pt.pointId, pt.release);
    }
    return m;
  }, [chartData]);

  const getDriftBadge = (level: ServiceDriftAnalysis['driftLevel'] | undefined) => {
    switch (level) {
      case 'NO_DRIFT':
        return {
          label: 'Healthy (No Drift)',
          color: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30',
          icon: <CheckCircle2 className="h-4 w-4 text-emerald-400" />
        };
      case 'SLIGHT_DRIFT':
        return {
          label: 'Slight Drift',
          color: 'text-sky-400 bg-sky-500/10 border-sky-500/30',
          icon: <Info className="h-4 w-4 text-sky-400" />
        };
      case 'MODERATE_DRIFT':
        return {
          label: 'Moderate Degradation',
          color: 'text-amber-400 bg-amber-500/10 border-amber-500/30',
          icon: <AlertTriangle className="h-4 w-4 text-amber-400" />
        };
      case 'CRITICAL_DRIFT':
        return {
          label: 'Critical Regression',
          color: 'text-rose-400 bg-rose-500/10 border-rose-500/30',
          icon: <AlertTriangle className="h-4 w-4 text-rose-400" />
        };
      case 'NO_DATA':
        return {
          label: 'No Telemetry Data',
          color: 'text-zinc-400 bg-zinc-500/10 border-zinc-500/30',
          icon: <AlertTriangle className="h-4 w-4 text-zinc-400" />
        };
      default:
        return {
          label: 'Unknown',
          color: 'text-text-muted bg-surface-secondary border-border',
          icon: <Activity className="h-4 w-4" />
        };
    }
  };

  const getTrendBadge = (direction: DriftForecast['trendDirection'] | undefined) => {
    switch (direction) {
      case 'IMPROVING':
        return { label: 'Improving', color: 'text-emerald-400', icon: <TrendingDown className="h-4 w-4 text-emerald-400" /> };
      case 'STABLE':
        return { label: 'Stable', color: 'text-sky-400', icon: <Activity className="h-4 w-4 text-sky-400" /> };
      case 'DEGRADING_STEADY':
        return { label: 'Degrading Steadily', color: 'text-amber-400', icon: <TrendingUp className="h-4 w-4 text-amber-400" /> };
      case 'DEGRADING_RAPIDLY':
        return { label: 'Degrading Rapidly', color: 'text-rose-400', icon: <TrendingUp className="h-4 w-4 text-rose-400" /> };
      default:
        return { label: 'Insufficient Data', color: 'text-text-muted', icon: <Activity className="h-4 w-4" /> };
    }
  };

  if (isLoading && !data) {
    return (
      <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
        <PerformanceFlowHeader
          currentStep="drift"
          services={availableServices}
          selectedService={selectedServiceId}
          onSelectService={handleSelectService}
          onAddService={handleAddService}
        />
        <div className="space-y-8">
          <div className="perf-shell p-8 sm:p-10">
            <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-6">
              <div className="space-y-3">
                <div className="h-3.5 w-48 rounded-full bg-white/[0.06] animate-pulse" />
                <div className="h-9 w-80 rounded-xl bg-white/[0.08] animate-pulse" />
                <div className="h-4 w-96 rounded-full bg-white/[0.05] animate-pulse" />
              </div>
              <div className="flex items-center gap-2.5 rounded-full border border-[#60A5FA]/35 bg-[#2563EB]/12 px-5 py-2.5 text-xs font-mono text-[#93C5FD]">
                <RefreshCw className="h-4 w-4 animate-spin" />
                <span>Synchronizing Prometheus, Jaeger &amp; MongoDB stores...</span>
              </div>
            </div>
          </div>

          <div className="grid gap-6 md:grid-cols-2">
            {[1, 2].map((i) => (
              <div key={i} className="h-36 perf-card animate-pulse" />
            ))}
          </div>

          <div className="h-80 perf-card p-8 flex flex-col items-center justify-center text-center">
            <RefreshCw className="h-8 w-8 animate-spin text-[#60A5FA] mb-4" />
            <h3 className="text-base font-medium text-zinc-100">Loading Historical Baselines &amp; Regression Model</h3>
            <p className="mt-2 text-xs text-zinc-400 max-w-md leading-relaxed">
              Pulling release version checkpoints from SQLite and MongoDB to compute OLS drift forecast...
            </p>
          </div>
        </div>
        <PerformanceStepFooter currentStep="drift" />
      </PageContainer>
    );
  }

  if (error || !data) {
    return (
      <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
        <PerformanceFlowHeader
          currentStep="drift"
          services={availableServices}
          selectedService={selectedServiceId}
          onSelectService={handleSelectService}
          onAddService={handleAddService}
        />
        <div className="flex flex-col items-center justify-center rounded-[28px] border border-rose-500/25 bg-rose-500/[0.05] p-14 text-center">
          <ServerCrash className="h-12 w-12 text-rose-400" />
          <h3 className="mt-5 font-serif-editorial text-2xl font-semibold text-rose-200">Telemetry Services Unreachable</h3>
          <p className="mt-2.5 max-w-lg text-sm text-zinc-400 leading-relaxed">
            {error || 'Unable to discover active services from Prometheus (:9090), Jaeger (:16686) or Telemetry Collector (:8787).'}
          </p>
          <div className="mt-7 perf-inner-tile px-5 py-4 text-left font-mono text-xs text-zinc-400">
            <p className="font-semibold text-zinc-200">Verify that your telemetry containers are running:</p>
            <p className="mt-1.5 text-emerald-400">docker compose up -d prometheus jaeger telemetry-collector</p>
          </div>
          <button
            type="button"
            onClick={() => fetchTelemetry()}
            disabled={isRefreshing}
            className="mt-7 perf-pill-primary px-6 py-2.5 text-xs"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
            Retry Discovery
          </button>
        </div>
        <PerformanceStepFooter currentStep="drift" />
      </PageContainer>
    );
  }

  if (!currentServiceAnalysis) {
    return (
      <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
        <PerformanceFlowHeader
          currentStep="drift"
          services={availableServices}
          selectedService={selectedServiceId}
          onSelectService={handleSelectService}
          onAddService={handleAddService}
        />
        <section className="perf-shell p-7 sm:p-10 space-y-6">
          <ShellBackdropArc />
          <div className="relative z-10 flex flex-wrap items-end justify-between gap-6">
            <div className="space-y-3">
              <div className="flex items-center gap-3">
                <span className="perf-eyebrow">Performance · Latency Drift (4% OP · 26.7% of P-Score)</span>
                <EditorialNodesDoodle />
              </div>
              <h1 className="text-3xl sm:text-4xl font-medium tracking-[-0.03em] text-zinc-100">
                Speed <EditorialHighlight accent="blue" underline="wave">trends</EditorialHighlight> &amp; slowdown forecast.
              </h1>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() => setIsHistoryOpen(true)}
                className="perf-pill-secondary px-4 py-2 text-xs"
              >
                <History className="h-3.5 w-3.5 text-[#60A5FA]" />
                Deployment History
              </button>
              <button
                type="button"
                onClick={() => fetchTelemetry()}
                disabled={isRefreshing}
                className="perf-pill-primary px-5 py-2 text-xs"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
                Refresh Evaluation
              </button>
            </div>
          </div>
        </section>

        <div className="flex flex-col items-center justify-center rounded-[28px] border border-amber-500/25 bg-amber-500/[0.05] p-14 text-center">
          <AlertTriangle className="h-10 w-10 text-amber-400" />
          <h3 className="mt-4 font-serif-editorial text-xl font-semibold text-zinc-100">
            No Connected Services Detected
          </h3>
          <p className="mt-2 max-w-lg text-sm leading-relaxed text-zinc-400">
            No running application services were discovered from Prometheus (:9090), Jaeger (:16686), or Docker.
            Start or connect your microservices, or add a target service above to evaluate live latency drift.
          </p>
          <button
            type="button"
            onClick={() => fetchTelemetry()}
            disabled={isRefreshing}
            className="mt-7 perf-pill-primary px-6 py-2.5 text-xs"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
            Retry Service Discovery
          </button>
        </div>

        <PerformanceStepFooter currentStep="drift" />

        <DeploymentHistoryModal
          isOpen={isHistoryOpen}
          onClose={() => setIsHistoryOpen(false)}
          selectedServiceId={selectedServiceId}
        />
      </PageContainer>
    );
  }

  const driftBadge = getDriftBadge(currentServiceAnalysis.driftLevel);
  const trendBadge = getTrendBadge(currentServiceAnalysis.forecast?.trendDirection);
  const isDegrading = currentServiceAnalysis.latencyDeltaMs > 0;

  return (
    <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
      <PerformanceFlowHeader
        currentStep="drift"
        services={availableServices}
        selectedService={selectedServiceId}
        onSelectService={handleSelectService}
        onAddService={handleAddService}
      />

      {/* Editorial Hero Shell */}
      <section className="perf-shell p-7 sm:p-10 lg:p-12 space-y-6">
        <ShellBackdropArc />

        <div className="relative z-10 flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <span className="perf-eyebrow">Latency Drift · 4% OP (26.7% of P-Score)</span>
            <EditorialNodesDoodle />
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-[11px] font-medium text-emerald-300">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
              Trend Forecast Active
            </span>
            {isRefreshing && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-[#FB923C]/35 bg-[#FB923C]/10 px-3 py-1 text-[11px] font-mono text-[#FB923C]">
                <RefreshCw className="h-3 w-3 animate-spin" />
                Syncing...
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {availableServices.length > 0 && (
              <label className="inline-flex items-center gap-2 rounded-full border border-white/[0.12] bg-[#0B0F17]/90 px-4 py-2 text-xs">
                <Server className="h-3.5 w-3.5 text-[#60A5FA] shrink-0" />
                <select
                  aria-label="Select microservice"
                  value={selectedServiceId}
                  onChange={(e) => handleSelectService(e.target.value)}
                  className="bg-transparent font-mono text-xs font-medium text-zinc-100 focus:outline-none cursor-pointer"
                >
                  {availableServices.map((svcId) => (
                    <option key={svcId} value={svcId} className="bg-[#101520] text-zinc-100">
                      {svcId}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <button
              type="button"
              onClick={() => setIsHistoryOpen(true)}
              className="perf-pill-secondary px-4 py-2 text-xs"
            >
              <History className="h-3.5 w-3.5 text-[#60A5FA]" />
              Deployment History
            </button>
            <button
              type="button"
              onClick={() => {
                fetchTelemetry();
                if (selectedServiceId) fetchCodeDeployments(selectedServiceId);
              }}
              disabled={isRefreshing}
              className="perf-pill-primary px-5 py-2 text-xs"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
              Refresh Evaluation
            </button>
          </div>
        </div>

        <div className="relative z-10 flex flex-wrap items-end justify-between gap-6">
          <div className="space-y-3 max-w-2xl">
            <h1 className="text-3xl sm:text-4xl lg:text-[42px] font-medium tracking-[-0.03em] leading-[1.15] text-zinc-100">
              Speed{' '}
              <EditorialHighlight accent="blue" underline="wave">
                trends
              </EditorialHighlight>{' '}
              &amp; slowdown{' '}
              <EditorialHighlight accent="perf" underline="none">
                forecast
              </EditorialHighlight>
              .
            </h1>
            <p className="text-[15px] leading-[1.7] text-zinc-400">
              Tracks whether each service is getting faster or slower compared to past releases, and warns early if response times are trending toward a slowdown.
            </p>
          </div>
          {lastRefreshed && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-white/[0.03] px-3.5 py-1.5 font-mono text-xs text-zinc-400">
              <Clock className="h-3.5 w-3.5 text-zinc-500" />
              Updated {lastRefreshed.toLocaleTimeString()}
            </span>
          )}
        </div>
      </section>

      {/* When the service has no telemetry data */}
      {(!currentServiceAnalysis.hasTelemetry && currentServiceAnalysis.driftLevel === 'NO_DATA') ||
      (currentServiceAnalysis.liveP95LatencyMs === 0 && currentServiceAnalysis.historicalBaselineMs === 0) ? (
        <div className="flex flex-col items-center justify-center rounded-[28px] border border-amber-500/25 bg-amber-500/[0.05] p-14 text-center">
          <AlertTriangle className="h-10 w-10 text-amber-400" />
          <h3 className="mt-4 font-serif-editorial text-xl font-semibold text-zinc-100">
            No Telemetry Data Found for &ldquo;{currentServiceAnalysis.serviceId}&rdquo;
          </h3>
          <p className="mt-2 max-w-lg text-sm leading-relaxed text-zinc-400">
            This service is not currently emitting metrics to Prometheus (:9090) or traces to Jaeger (:16686).
            No live P95 latency measurements or historical deployment baselines exist for this target.
          </p>
          <div className="mt-7 flex flex-wrap items-center justify-center gap-2.5">
            <span className="text-xs text-zinc-500 mr-1">Active cluster targets:</span>
            {discovered?.allServices?.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => handleSelectService(s)}
                className="rounded-full border border-white/[0.12] bg-[#141924] px-3.5 py-1.5 font-mono text-xs text-zinc-200 hover:border-[#60A5FA]/50 transition-colors"
              >
                {s}
              </button>
            )) || <span className="text-xs text-zinc-500">None</span>}
          </div>
        </div>
      ) : (
        <>
          {/* Spacious 2-Column KPI Cards */}
          <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
            <div className="perf-card perf-card-lift p-6 sm:p-8 space-y-4">
              <div className="flex items-center justify-between">
                <span className="perf-eyebrow">Drift Penalty · 4% OP (26.7% Wt)</span>
                <div className="flex items-center gap-2">
                  <Zap className="h-4 w-4 text-[#FB923C]" />
                  <EditorialSparkle className="h-4 w-4" />
                </div>
              </div>
              <div className="pt-1">
                <span className={`inline-flex items-center gap-2 rounded-full border px-4 py-1.5 text-xs font-semibold ${driftBadge.color}`}>
                  {driftBadge.icon}
                  {driftBadge.label}
                </span>
              </div>
              <p className="text-sm font-mono text-zinc-400">
                Delta{' '}
                <span className={isDegrading ? 'text-amber-400 font-semibold' : 'text-emerald-400 font-semibold'}>
                  {isDegrading ? '+' : ''}{currentServiceAnalysis.latencyDeltaMs.toFixed(1)} ms
                </span>{' '}
                · Penalty {currentServiceAnalysis.driftScore.toFixed(3)}
              </p>
            </div>

            <div className="perf-card perf-card-lift p-6 sm:p-8 space-y-4">
              <div className="flex items-center justify-between">
                <span className="perf-eyebrow">Forecast Trajectory</span>
                <div className="flex items-center gap-2">
                  {trendBadge.icon}
                  <EditorialSparkle className="h-4 w-4" />
                </div>
              </div>
              <div className="pt-1">
                <span className={`font-serif-editorial text-2xl font-semibold ${trendBadge.color}`}>
                  {trendBadge.label}
                </span>
              </div>
              <p className="text-sm text-zinc-400">
                {currentServiceAnalysis.forecast?.estimatedDeploymentsToSLABreach !== null &&
                currentServiceAnalysis.forecast?.estimatedDeploymentsToSLABreach !== undefined
                  ? `Projected SLA breach in ~${currentServiceAnalysis.forecast.estimatedDeploymentsToSLABreach} release(s)`
                  : 'Trending well within acceptable SLA limits'}
              </p>
            </div>
          </div>

          {/* Main Trend & Prediction Chart */}
          <div className="perf-card p-6 sm:p-8 space-y-6">
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-white/[0.07] pb-6">
              <div className="space-y-1.5">
                <span className="perf-eyebrow">OLS Regression Horizon</span>
                <h2 className="text-xl sm:text-2xl font-medium tracking-tight text-zinc-100">
                  Latency progression for{' '}
                  <span className="font-serif-editorial font-semibold text-[#60A5FA]">
                    {currentServiceAnalysis.serviceId}
                  </span>
                </h2>
                <p className="text-xs sm:text-sm text-zinc-400">
                  Historical telemetry (solid blue) → Code deployments (green markers) → Live active latency → Predicted releases (dashed orange)
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-4 text-xs font-mono pt-1">
                <div className="flex items-center gap-2">
                  <span className="h-2.5 w-2.5 rounded-full bg-sky-400" />
                  <span className="text-zinc-400">Historical</span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="h-2.5 w-2.5 rounded-full bg-emerald-400 ring-2 ring-emerald-500/30" />
                  <span className="text-emerald-300">
                    Deploys ({codeDeploymentPoints.length})
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="h-2.5 w-2.5 rounded-full bg-[#FB923C]" />
                  <span className="text-zinc-400">Forecast</span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="h-0.5 w-3.5 bg-zinc-500" />
                  <span className="text-zinc-400">Baseline ({currentServiceAnalysis.historicalBaselineMs}ms)</span>
                </div>
              </div>
            </div>

            <div className="h-96 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartData} margin={{ top: 16, right: 30, left: 0, bottom: 10 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.1)" />
                  <XAxis
                    dataKey="pointId"
                    stroke="#71717A"
                    fontSize={12}
                    tickLine={false}
                    tickFormatter={(id: string) => pointLabelMap.get(id) ?? id}
                  />
                  <YAxis
                    stroke="#71717A"
                    fontSize={12}
                    unit="ms"
                    domain={['dataMin - 5', 'dataMax + 10']}
                    tickLine={false}
                  />
                  <Tooltip
                    content={({ active, payload }) => {
                      if (!active || !payload || payload.length === 0) return null;
                      const pt = payload[0]?.payload;
                      if (!pt) return null;
                      const latencyVal = pt.actualLatency ?? pt.forecastLatency;
                      return (
                        <div className="rounded-2xl border border-white/[0.12] bg-[#0F141F]/95 px-4 py-3 text-xs shadow-2xl backdrop-blur-md">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-zinc-100">{pt.release}</span>
                            {pt.isCodeDeployment ? (
                              <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                                CODE DEPLOY
                              </span>
                            ) : (
                              <span className="rounded-full border border-white/[0.1] bg-white/[0.05] px-2 py-0.5 text-[10px] text-zinc-400">
                                {pt.type}
                              </span>
                            )}
                          </div>
                          <p className="mt-1.5 font-mono text-[11px] text-zinc-400">{pt.date}</p>
                          {latencyVal !== null && latencyVal !== undefined && (
                            <p className="mt-2 font-mono text-zinc-100">
                              P95 Latency:{' '}
                              <strong className={pt.isCodeDeployment ? 'text-emerald-400' : 'text-sky-400'}>
                                {Number(latencyVal).toFixed(1)} ms
                              </strong>
                            </p>
                          )}
                          <p className="font-mono text-[11px] text-zinc-400">
                            Baseline: {Number(pt.baseline).toFixed(1)} ms
                          </p>
                          {pt.isCodeDeployment && (pt.branch || pt.commitSha || pt.author) && (
                            <div className="mt-2 space-y-0.5 border-t border-white/[0.08] pt-2 font-mono text-[10px] text-zinc-300">
                              {pt.branch && <div>Branch: {pt.branch}</div>}
                              {pt.commitSha && <div>Commit: {pt.commitSha.slice(0, 7)}</div>}
                              {pt.author && <div>Author: {pt.author}</div>}
                            </div>
                          )}
                        </div>
                      );
                    }}
                  />
                  <Legend verticalAlign="top" height={36} />
                  <ReferenceLine
                    y={currentServiceAnalysis.historicalBaselineMs}
                    stroke="#71717A"
                    strokeDasharray="4 4"
                    label={{
                      value: `Baseline: ${currentServiceAnalysis.historicalBaselineMs}ms`,
                      fill: '#A1A1AA',
                      fontSize: 11,
                      position: 'insideBottomRight'
                    }}
                  />
                  {codeDeploymentPoints.map((pt) => (
                    <ReferenceLine
                      key={`deploy-line-${pt.pointId}`}
                      x={pt.pointId}
                      stroke="#10B981"
                      strokeDasharray="3 3"
                      strokeOpacity={0.55}
                      label={{
                        value: pt.prNumber !== undefined ? `PR #${pt.prNumber}` : pt.commitSha ? pt.commitSha.slice(0, 7) : 'Deploy',
                        fill: '#34D399',
                        fontSize: 10,
                        position: 'top',
                      }}
                    />
                  ))}
                  <Line
                    type="monotone"
                    dataKey="actualLatency"
                    name="Actual P95 Latency"
                    stroke="#60A5FA"
                    strokeWidth={2.5}
                    dot={{ r: 4, fill: '#60A5FA', strokeWidth: 0 }}
                    activeDot={{ r: 6 }}
                    connectNulls={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="codeDeploymentLatency"
                    name="Code Deployments"
                    stroke="transparent"
                    strokeWidth={0}
                    dot={{ r: 6, fill: '#10B981', stroke: '#064E3B', strokeWidth: 2 }}
                    activeDot={{ r: 8, fill: '#34D399', stroke: '#064E3B', strokeWidth: 2 }}
                    connectNulls={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="forecastLatency"
                    name="Forecasted Latency"
                    stroke="#FB923C"
                    strokeWidth={2.5}
                    strokeDasharray="5 5"
                    dot={{ r: 4, fill: '#FB923C', strokeWidth: 0 }}
                    activeDot={{ r: 6 }}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Diagnostic & Warning Cards */}
          <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
            <div className="perf-card perf-card-lift p-6 sm:p-7 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-base font-medium flex items-center gap-2.5 text-zinc-100">
                  <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                  <span className="font-serif-editorial font-semibold">Engine Diagnostic</span>
                </h3>
                <EditorialSparkle className="h-4 w-4" />
              </div>
              <p className="text-sm leading-[1.7] text-zinc-400">
                {currentServiceAnalysis.recommendation}
              </p>
            </div>

            <div className="perf-card perf-card-lift p-6 sm:p-7 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-base font-medium flex items-center gap-2.5 text-zinc-100">
                  <AlertTriangle className="h-4 w-4 text-[#F5C451]" />
                  <span className="font-serif-editorial font-semibold">Proactive Trend Advisory</span>
                </h3>
                <EditorialSparkle className="h-4 w-4" />
              </div>
              <p className="text-sm leading-[1.7] text-zinc-400">
                {currentServiceAnalysis.forecast?.proactiveWarning || 'No warning generated.'}
              </p>
            </div>
          </div>

          {/* Deployment Table */}
          <div className="perf-card overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.07] px-6 py-5 sm:px-8">
              <div className="space-y-1">
                <span className="perf-eyebrow">Release Checkpoints</span>
                <h3 className="text-lg font-medium text-zinc-100">
                  Deployment Latency Records ({currentServiceAnalysis.serviceId})
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setIsHistoryOpen(true)}
                className="perf-pill-secondary px-4 py-2 text-xs"
              >
                <History className="h-3.5 w-3.5 text-[#60A5FA]" />
                View Full History
              </button>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs font-mono">
                <thead className="bg-white/[0.02] text-zinc-500 border-b border-white/[0.07] uppercase tracking-wider text-[11px]">
                  <tr>
                    <th className="px-6 py-4 font-medium">Release</th>
                    <th className="px-6 py-4 font-medium">Evaluation Date</th>
                    <th className="px-6 py-4 font-medium">P95 Latency</th>
                    <th className="px-6 py-4 font-medium">Type</th>
                    <th className="px-6 py-4 font-medium">Variance vs Baseline</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05] text-zinc-300">
                  {[
                    ...mergedHistoricalRecords,
                    {
                      version: 'Live (Current)',
                      evaluatedAt: 'Current',
                      p95LatencyMs: currentServiceAnalysis.liveP95LatencyMs,
                    },
                  ].map((h, i) => {
                    const isLive = h.version.toLowerCase().startsWith('live');
                    const isCodeDeploy = !isLive && isCodeDeploymentRecord(h);
                    const diff = h.p95LatencyMs - currentServiceAnalysis.historicalBaselineMs;
                    return (
                      <tr
                        key={`hist-${i}`}
                        className={
                          isLive
                            ? 'bg-[#FB923C]/[0.06] text-zinc-100'
                            : isCodeDeploy
                              ? 'bg-emerald-500/[0.05] text-zinc-100'
                              : 'hover:bg-white/[0.02] transition-colors'
                        }
                      >
                        <td className="px-6 py-4 font-semibold">
                          <div className="flex items-center gap-2">
                            {h.prNumber !== undefined ? (
                              <GitPullRequest className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                            ) : h.commitSha ? (
                              <GitCommitHorizontal className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                            ) : null}
                            <span>{h.version}</span>
                          </div>
                          {(h.branch || h.commitSha || h.author) && (
                            <div className="mt-1 flex flex-wrap items-center gap-2 text-[10px] font-normal text-zinc-500">
                              {h.branch && (
                                <span className="inline-flex items-center gap-1 text-sky-300">
                                  <GitBranch className="h-2.5 w-2.5" />
                                  {h.branch}
                                </span>
                              )}
                              {h.commitSha && <span>{h.commitSha.slice(0, 7)}</span>}
                              {h.author && <span>by {h.author}</span>}
                            </div>
                          )}
                        </td>
                        <td className="px-6 py-4 text-zinc-500">{h.evaluatedAt}</td>
                        <td className="px-6 py-4 font-semibold text-zinc-100">
                          {h.p95LatencyMs.toFixed(1)} ms
                        </td>
                        <td className="px-6 py-4">
                          <span
                            className={`inline-block rounded-full px-3 py-0.5 text-[10px] font-semibold ${
                              isLive
                                ? 'bg-[#FB923C]/15 text-[#FB923C] border border-[#FB923C]/30'
                                : isCodeDeploy
                                  ? 'border border-emerald-500/30 bg-emerald-500/12 text-emerald-300'
                                  : 'bg-white/[0.05] text-zinc-400'
                            }`}
                          >
                            {isLive ? 'LIVE ACTIVE' : isCodeDeploy ? 'CODE DEPLOYMENT' : 'HISTORICAL'}
                          </span>
                        </td>
                        <td className={`px-6 py-4 ${diff > 0 ? 'text-amber-400' : 'text-emerald-400'}`}>
                          {diff > 0 ? `+${diff.toFixed(1)} ms` : `${diff.toFixed(1)} ms`}
                        </td>
                      </tr>
                    );
                  })}

                  {currentServiceAnalysis.forecast?.predictedDeployments.map((f, i) => {
                    const diff = f.predictedP95Ms - currentServiceAnalysis.historicalBaselineMs;
                    return (
                      <tr key={`pred-${i}`} className="bg-white/[0.015]">
                        <td className="px-6 py-4 font-semibold text-[#FB923C]">{f.version}</td>
                        <td className="px-6 py-4 text-zinc-500">{f.evaluatedAt}</td>
                        <td className="px-6 py-4 font-semibold text-[#FB923C]">
                          {f.predictedP95Ms.toFixed(1)} ms
                        </td>
                        <td className="px-6 py-4">
                          <span className="inline-block rounded-full bg-[#FB923C]/12 border border-[#FB923C]/30 text-[#FB923C] px-3 py-0.5 text-[10px] font-semibold">
                            PREDICTED
                          </span>
                        </td>
                        <td className={`px-6 py-4 ${diff > 0 ? 'text-amber-400' : 'text-emerald-400'}`}>
                          +{diff.toFixed(1)} ms
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {/* Bottom Step Navigation Footer */}
      <PerformanceStepFooter currentStep="drift" />

      {/* Past Deployment History Side Drawer */}
      <DeploymentHistoryModal
        isOpen={isHistoryOpen}
        onClose={() => setIsHistoryOpen(false)}
        selectedServiceId={selectedServiceId}
      />
    </PageContainer>
  );
};
