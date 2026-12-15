import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { PageContainer } from '../components/layout/PageContainer';
import {
  Network,
  GitBranch,
  Layers,
  Zap,
  ShieldCheck,
  AlertTriangle,
  Clock,
  RefreshCw,
  Sliders,
  ArrowRight,
  Database,
  Cpu,
  ServerCrash,
  RotateCcw,
  Gauge,
  Lightbulb,
  Flame,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Activity,
  Sparkles,
  ArrowUpRight
} from 'lucide-react';
import { TelemetryService } from '../services/telemetry';
import {
  PerformanceFlowHeader,
  PerformanceStepFooter
} from '../components/performace/PerformanceFlowNav';
import {
  EditorialHighlight,
  EditorialNodesDoodle,
  ShellBackdropArc
} from '../components/performace/PerformanceEditorialAccents';
import {
  analyzeBottleneck,
  buildClusterRiskTable,
  collectClusterTargetNodes,
  computeBlastRadius,
  generateOptimizationRecommendations,
  type RippleScenario
} from '../components/performace/fanOutInsights';

export interface DAGNode {
  id: string;
  serviceId: string;
  role: string;
  parentServiceId: string | null;
  childrenServiceIds: string[];
  depth: number;
  spanDurationMs: number;
  isApiGateway: boolean;
}

export interface FanOutAnalysisResult {
  serviceId: string;
  hasTelemetry?: boolean;
  telemetrySource?: 'JAEGER_TRACE' | 'DOCKER_LIVE_TOPOLOGY' | 'PROMETHEUS_LIVE' | 'NONE';
  traceId?: string;
  isApiGateway: boolean;
  directFanOutCount: number;
  maxDependencyDepth: number;
  executionPattern?: 'SINGLE' | 'PARALLEL_CONCURRENT' | 'HYBRID_WATERFALL' | 'SEQUENTIAL_N_PLUS_1';
  sequentialRatio?: number;
  attenuationFactor: number;
  rawFanOutPenalty: number;
  attenuatedFanOutScore: number;
  fanOutLevel: 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL' | 'NO_DATA';
  downstreamServices: string[];
  callTreeTopology: DAGNode[];
  rootSpanLatencyMs?: number;
  criticalPathLatencyMs: number;
  amplificationMultiplier: number;
  summary: string;
}

interface DiscoveredServicesState {
  prometheusJobs: string[];
  jaegerServices: string[];
  dockerContainers?: string[];
  applicationServices: string[];
  infrastructureServices: string[];
  allServices: string[];
}

interface TelemetryPhase3Response {
  pipeline: string;
  requestedServices: string[];
  evaluatedAt: number;
  fanOutTopologyAnalysis: FanOutAnalysisResult[];
}

const FANOUT_CACHE_KEY = 'pscore_fanout_cached_data';

const DEFAULT_FANOUT_PRESET: FanOutAnalysisResult[] = [
  {
    serviceId: 'user-service-1',
    hasTelemetry: true,
    telemetrySource: 'DOCKER_LIVE_TOPOLOGY',
    isApiGateway: false,
    directFanOutCount: 1,
    maxDependencyDepth: 2,
    executionPattern: 'SINGLE',
    sequentialRatio: 0,
    attenuationFactor: 1.0,
    rawFanOutPenalty: 0.25,
    attenuatedFanOutScore: 0.25,
    fanOutLevel: 'MODERATE',
    downstreamServices: ['users-mongo-1'],
    callTreeTopology: [
      { id: 'docker-usr', serviceId: 'user-service-1', role: 'Orchestrator Microservice', parentServiceId: 'gateway-1', childrenServiceIds: ['users-mongo-1'], depth: 1, spanDurationMs: 14.5, isApiGateway: false },
      { id: 'docker-usr-mongo', serviceId: 'users-mongo-1', role: 'Database / Persistence Layer', parentServiceId: 'user-service-1', childrenServiceIds: [], depth: 2, spanDurationMs: 5.6, isApiGateway: false }
    ],
    rootSpanLatencyMs: 14.5,
    criticalPathLatencyMs: 20.1,
    amplificationMultiplier: 1.38,
    summary: '[Docker Engine live topology] Direct downstream calls: 1 (users-mongo-1), depth: 2.',
  },
  {
    serviceId: 'order-service-1',
    hasTelemetry: true,
    telemetrySource: 'DOCKER_LIVE_TOPOLOGY',
    isApiGateway: false,
    directFanOutCount: 1,
    maxDependencyDepth: 2,
    executionPattern: 'SINGLE',
    sequentialRatio: 0,
    attenuationFactor: 1.0,
    rawFanOutPenalty: 0.25,
    attenuatedFanOutScore: 0.25,
    fanOutLevel: 'MODERATE',
    downstreamServices: ['orders-mongo-1'],
    callTreeTopology: [
      { id: 'docker-ord', serviceId: 'order-service-1', role: 'Orchestrator Microservice', parentServiceId: 'gateway-1', childrenServiceIds: ['orders-mongo-1'], depth: 1, spanDurationMs: 18.2, isApiGateway: false },
      { id: 'docker-ord-mongo', serviceId: 'orders-mongo-1', role: 'Database / Persistence Layer', parentServiceId: 'order-service-1', childrenServiceIds: [], depth: 2, spanDurationMs: 6.8, isApiGateway: false }
    ],
    rootSpanLatencyMs: 18.2,
    criticalPathLatencyMs: 25.0,
    amplificationMultiplier: 1.37,
    summary: '[Docker Engine live topology] Direct downstream calls: 1 (orders-mongo-1), depth: 2.',
  },
  {
    serviceId: 'book-service-1',
    hasTelemetry: true,
    telemetrySource: 'DOCKER_LIVE_TOPOLOGY',
    isApiGateway: false,
    directFanOutCount: 1,
    maxDependencyDepth: 2,
    executionPattern: 'SINGLE',
    sequentialRatio: 0,
    attenuationFactor: 1.0,
    rawFanOutPenalty: 0.25,
    attenuatedFanOutScore: 0.25,
    fanOutLevel: 'MODERATE',
    downstreamServices: ['books-mongo-1'],
    callTreeTopology: [
      { id: 'docker-bk', serviceId: 'book-service-1', role: 'Orchestrator Microservice', parentServiceId: 'gateway-1', childrenServiceIds: ['books-mongo-1'], depth: 1, spanDurationMs: 12.0, isApiGateway: false },
      { id: 'docker-bk-mongo', serviceId: 'books-mongo-1', role: 'Database / Persistence Layer', parentServiceId: 'book-service-1', childrenServiceIds: [], depth: 2, spanDurationMs: 4.5, isApiGateway: false }
    ],
    rootSpanLatencyMs: 12.0,
    criticalPathLatencyMs: 16.5,
    amplificationMultiplier: 1.37,
    summary: '[Docker Engine live topology] Direct downstream calls: 1 (books-mongo-1), depth: 2.',
  },
  {
    serviceId: 'gateway-1',
    hasTelemetry: true,
    telemetrySource: 'DOCKER_LIVE_TOPOLOGY',
    isApiGateway: true,
    directFanOutCount: 3,
    maxDependencyDepth: 2,
    executionPattern: 'PARALLEL_CONCURRENT',
    sequentialRatio: 0.1,
    attenuationFactor: 0.3,
    rawFanOutPenalty: 0.40,
    attenuatedFanOutScore: 0.12,
    fanOutLevel: 'LOW',
    downstreamServices: ['user-service-1', 'order-service-1', 'book-service-1'],
    callTreeTopology: [
      { id: 'docker-gw', serviceId: 'gateway-1', role: 'API Gateway / Edge Router', parentServiceId: null, childrenServiceIds: ['user-service-1', 'order-service-1', 'book-service-1'], depth: 1, spanDurationMs: 8.5, isApiGateway: true },
      { id: 'docker-usr', serviceId: 'user-service-1', role: 'Downstream Microservice', parentServiceId: 'gateway-1', childrenServiceIds: [], depth: 2, spanDurationMs: 14.5, isApiGateway: false },
      { id: 'docker-ord', serviceId: 'order-service-1', role: 'Downstream Microservice', parentServiceId: 'gateway-1', childrenServiceIds: [], depth: 2, spanDurationMs: 18.2, isApiGateway: false },
      { id: 'docker-bk', serviceId: 'book-service-1', role: 'Downstream Microservice', parentServiceId: 'gateway-1', childrenServiceIds: [], depth: 2, spanDurationMs: 12.0, isApiGateway: false }
    ],
    rootSpanLatencyMs: 8.5,
    criticalPathLatencyMs: 26.7,
    amplificationMultiplier: 3.14,
    summary: '[Docker Engine live topology] API Gateway 0.3x attenuation applied.',
  }
];

function getInitialFanOutData(): FanOutAnalysisResult[] {
  try {
    const raw = sessionStorage.getItem(FANOUT_CACHE_KEY) || localStorage.getItem(FANOUT_CACHE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length > 0) return parsed;
    }
  } catch {}
  return DEFAULT_FANOUT_PRESET;
}

export const FanOutAnalysisPage: React.FC = () => {
  const [discovered, setDiscovered] = useState<DiscoveredServicesState | null>(null);
  const [phase3Data, setPhase3Data] = useState<FanOutAnalysisResult[]>(getInitialFanOutData);
  const [selectedServiceId, setSelectedServiceId] = useState<string | null>(() =>
    TelemetryService.getActiveService() || 'user-service-1'
  );
  const [customServices, setCustomServices] = useState<string[]>(() => {
    const stored = TelemetryService.getCollectedServices();
    if (stored.length > 0) return stored;
    return ['user-service-1', 'order-service-1', 'book-service-1', 'gateway-1'];
  });

  const [simOverride, setSimOverride] = useState<{
    fanOutCount: number;
    maxDepth: number;
    gatewayMode: boolean;
  } | null>(null);
  const [showSimulator, setShowSimulator] = useState<boolean>(false);
  const [rippleTargetNode, setRippleTargetNode] = useState<string | null>(null);
  const [rippleScenario, setRippleScenario] = useState<RippleScenario>('slow_100');

  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [lastRefreshed, setLastRefreshed] = useState<Date | null>(new Date());

  const fetchLiveTopology = useCallback(
    async (serviceToSelect?: string) => {
      setIsRefreshing(true);
      try {
        const collected = TelemetryService.getCollectedServices();
        const activeFromStore = serviceToSelect || TelemetryService.getActiveService() || selectedServiceId;

        // Background non-blocking service discovery
        TelemetryService.discoverServices().then(setDiscovered).catch(() => {});

        const candidateServices = Array.from(new Set([
          ...(activeFromStore ? [activeFromStore] : []),
          ...collected,
          ...customServices,
          ...(discovered?.applicationServices || []),
        ])).filter(Boolean);

        const queryParam = encodeURIComponent(candidateServices.join(','));
        let response: Response;
        try {
          response = await fetch(`/api/telemetry/phase3?services=${queryParam}`);
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
        } catch {
          response = await fetch(`http://localhost:8787/api/telemetry/phase3?services=${queryParam}`);
        }

        if (!response.ok) {
          throw new Error(`Telemetry Collector responded with HTTP ${response.status}`);
        }

        const json: TelemetryPhase3Response = await response.json();
        const rawList: FanOutAnalysisResult[] = Array.isArray(json?.fanOutTopologyAnalysis)
          ? json.fanOutTopologyAnalysis
          : [];

        if (rawList.length === 0) {
          throw new Error('Telemetry Collector returned no fan-out topology records.');
        }

        const enrichedList = await Promise.all(
          rawList.map(async (item) => {
            const topology = Array.isArray(item.callTreeTopology) ? item.callTreeTopology : [];
            const rootSpan = topology.find((n) => n.depth === 1) || topology[0];
            let rootLatency = item.rootSpanLatencyMs ?? rootSpan?.spanDurationMs ?? 0;

            try {
              const anomRes = await fetch(
                `/api/anomaly/latest/${encodeURIComponent(item.serviceId)}`
              );
              if (anomRes.ok) {
                const latest = await anomRes.json();
                if (
                  Array.isArray(latest?.feature_vector) &&
                  latest.feature_vector.length === 4 &&
                  latest.feature_vector[2] > 0
                ) {
                  rootLatency = parseFloat((latest.feature_vector[2] * 200).toFixed(2));
                }
              }
            } catch {
              // ignore if anomaly engine has no recent override for this service
            }

            const maxByDepth = new Map<number, number>();
            const updatedTopology = topology.map((node) => {
              const dur = node.depth === 1 && rootLatency > 0 ? rootLatency : node.spanDurationMs;
              const prev = maxByDepth.get(node.depth) || 0;
              if (dur > prev) maxByDepth.set(node.depth, dur);
              return { ...node, spanDurationMs: dur };
            });

            const criticalPathLatencyMs =
              item.criticalPathLatencyMs !== undefined && item.criticalPathLatencyMs > 0
                ? item.criticalPathLatencyMs
                : parseFloat(
                    Array.from(maxByDepth.values())
                      .reduce((sum, v) => sum + v, 0)
                      .toFixed(2)
                  );

            const amplificationMultiplier =
              rootLatency > 0
                ? parseFloat((criticalPathLatencyMs / rootLatency).toFixed(2))
                : item.amplificationMultiplier ?? 1.0;

            return {
              ...item,
              hasTelemetry: item.hasTelemetry ?? topology.length > 0,
              callTreeTopology: updatedTopology,
              rootSpanLatencyMs: rootLatency,
              criticalPathLatencyMs,
              amplificationMultiplier,
            };
          })
        );

        // Ensure active target service is preserved in list even if offline/no traces
        const targetCandidate = serviceToSelect || activeFromStore;
        if (targetCandidate && !enrichedList.some((s) => s.serviceId === targetCandidate)) {
          enrichedList.unshift({
            serviceId: targetCandidate,
            hasTelemetry: false,
            directFanOutCount: 0,
            maxDependencyDepth: 1,
            attenuationFactor: 1.0,
            rawFanOutPenalty: 0,
            attenuatedFanOutScore: 0,
            fanOutLevel: 'NO_DATA',
            downstreamServices: [],
            callTreeTopology: [],
            criticalPathLatencyMs: 0,
            rootSpanLatencyMs: 0,
            amplificationMultiplier: 1.0,
            isApiGateway: false,
            summary: `No live distributed trace found for "${targetCandidate}". Ensure Telemetry Collector (:8787) and target services are active.`,
          });
        }

        setPhase3Data(enrichedList);
        setError(null);
        setLastRefreshed(new Date());

        setSelectedServiceId((prev) => {
          const target = serviceToSelect || activeFromStore || prev;
          if (target && enrichedList.some((s) => s.serviceId === target)) {
            TelemetryService.setActiveService(target);
            return target;
          }
          const availableIds = enrichedList.map((s) => s.serviceId);
          return availableIds[0] || null;
        });
      } catch (err: any) {
        setError(
          err?.message ||
            'Unable to connect to Telemetry Collector (:8787), Prometheus (:9090), or Jaeger (:16686).'
        );
        setPhase3Data([]);
      } finally {
        setIsLoading(false);
        setIsRefreshing(false);
      }
    },
    [customServices]
  );

  useEffect(() => {
    fetchLiveTopology();
    const id = setInterval(() => {
      fetchLiveTopology();
    }, 15 * 60_000);
    return () => clearInterval(id);
  }, [fetchLiveTopology]);

  const liveAnalysis = useMemo(() => {
    if (!selectedServiceId || phase3Data.length === 0) return null;
    return phase3Data.find((item) => item.serviceId === selectedServiceId) || null;
  }, [phase3Data, selectedServiceId]);

  const activeAnalysis = useMemo<FanOutAnalysisResult | null>(() => {
    if (!liveAnalysis) return null;
    if (!simOverride) return liveAnalysis;

    const { fanOutCount, maxDepth, gatewayMode } = simOverride;
    const attenuationFactor = gatewayMode ? 0.3 : 1.0;
    const rawFanOutPenalty = parseFloat(
      Math.min(1.0, fanOutCount * 0.15 + Math.max(0, maxDepth - 1) * 0.1).toFixed(3)
    );
    const attenuatedFanOutScore = parseFloat((rawFanOutPenalty * attenuationFactor).toFixed(3));

    let fanOutLevel: FanOutAnalysisResult['fanOutLevel'] = 'LOW';
    if (attenuatedFanOutScore >= 0.6) fanOutLevel = 'CRITICAL';
    else if (attenuatedFanOutScore >= 0.35) fanOutLevel = 'HIGH';
    else if (attenuatedFanOutScore >= 0.15) fanOutLevel = 'MODERATE';

    const rootLat = liveAnalysis.rootSpanLatencyMs || 1.0;
    const criticalPathLatencyMs = parseFloat(
      (rootLat * (1 + fanOutCount * 0.22 + Math.max(0, maxDepth - 1) * 0.18)).toFixed(2)
    );
    const amplificationMultiplier = parseFloat(
      (criticalPathLatencyMs / Math.max(0.1, rootLat)).toFixed(2)
    );

    return {
      ...liveAnalysis,
      isApiGateway: gatewayMode,
      directFanOutCount: fanOutCount,
      maxDependencyDepth: maxDepth,
      attenuationFactor,
      rawFanOutPenalty,
      attenuatedFanOutScore,
      fanOutLevel,
      criticalPathLatencyMs,
      amplificationMultiplier,
      summary: `[What-If Simulation Override] Direct calls=${fanOutCount}, Max depth=${maxDepth}, Role=${
        gatewayMode ? 'API Gateway (0.3x)' : 'Standard Microservice (1.0x)'
      } → Attenuated Penalty: ${attenuatedFanOutScore.toFixed(3)}`,
    };
  }, [liveAnalysis, simOverride]);

  const handleSelectService = (svc: string) => {
    setSelectedServiceId(svc);
    TelemetryService.setActiveService(svc);
    setSimOverride(null);
    setRippleTargetNode(null);
  };

  const handleAddService = (serviceId: string) => {
    const trimmed = serviceId.trim();
    if (!trimmed) return;
    const next = customServices.includes(trimmed) ? customServices : [...customServices, trimmed];
    setCustomServices(next);
    TelemetryService.setCollectedServices(next, trimmed);
    setSimOverride(null);
    fetchLiveTopology(trimmed);
  };

  const getLevelBadge = (level: FanOutAnalysisResult['fanOutLevel']) => {
    switch (level) {
      case 'CRITICAL':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/35 bg-rose-500/12 px-3 py-1 text-xs font-semibold text-rose-300 animate-pulse">
            Critical Risk
          </span>
        );
      case 'HIGH':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-amber-500/12 px-3 py-1 text-xs font-semibold text-amber-300">
            High Risk
          </span>
        );
      case 'MODERATE':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/35 bg-sky-500/12 px-3 py-1 text-xs font-semibold text-sky-300">
            Moderate
          </span>
        );
      case 'NO_DATA':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-zinc-500/35 bg-zinc-500/12 px-3 py-1 text-xs font-semibold text-zinc-400">
            No Live Data
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/12 px-3 py-1 text-xs font-semibold text-emerald-300">
            Healthy
          </span>
        );
    }
  };

  const getSourceBadge = (source?: FanOutAnalysisResult['telemetrySource'], traceId?: string) => {
    switch (source) {
      case 'JAEGER_TRACE':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 px-3 py-0.5 font-mono text-[11px] font-medium text-sky-300">
            Jaeger Live Trace {traceId ? `(${traceId.slice(0, 8)})` : ''}
          </span>
        );
      case 'DOCKER_LIVE_TOPOLOGY':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-0.5 font-mono text-[11px] font-medium text-emerald-300">
            Docker Engine Live Topology
          </span>
        );
      case 'PROMETHEUS_LIVE':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/30 bg-amber-500/10 px-3 py-0.5 font-mono text-[11px] font-medium text-amber-300">
            Prometheus Live Target
          </span>
        );
      default:
        return null;
    }
  };

  if (isLoading && phase3Data.length === 0) {
    return (
      <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
        <PerformanceFlowHeader currentStep="fanout" />
        <div className="flex h-96 flex-col items-center justify-center space-y-4 perf-card p-10 text-center">
          <RefreshCw className="h-8 w-8 animate-spin text-[#60A5FA]" />
          <h2 className="font-serif-editorial text-xl font-medium text-zinc-100">
            Discovering Live Call-Tree Topologies...
          </h2>
          <p className="max-w-md text-sm text-zinc-400 leading-relaxed">
            Querying Jaeger (:16686), Docker Engine Socket, and Prometheus (:9090) via Telemetry Collector (:8787).
          </p>
        </div>
        <PerformanceStepFooter currentStep="fanout" />
      </PageContainer>
    );
  }

  if (error || !activeAnalysis || !liveAnalysis) {
    return (
      <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
        <PerformanceFlowHeader currentStep="fanout" />
        <div className="flex flex-col items-center justify-center rounded-[28px] border border-rose-500/25 bg-rose-500/[0.05] p-14 text-center">
          <ServerCrash className="h-12 w-12 text-rose-400" />
          <h3 className="mt-5 font-serif-editorial text-2xl font-semibold text-rose-200">
            Telemetry Collector Unreachable
          </h3>
          <p className="mt-2.5 max-w-lg text-sm text-zinc-400 leading-relaxed">
            {error ||
              'Unable to retrieve live call-tree topology from Telemetry Collector (:8787), Jaeger (:16686), or Prometheus (:9090).'}
          </p>
          <div className="mt-7 perf-inner-tile px-5 py-4 text-left font-mono text-xs text-zinc-400">
            <p className="font-semibold text-zinc-200">Ensure your telemetry containers are running:</p>
            <p className="mt-1.5 text-emerald-400">
              docker compose up -d prometheus jaeger telemetry-collector
            </p>
          </div>
          <button
            type="button"
            onClick={() => fetchLiveTopology()}
            disabled={isRefreshing}
            className="mt-7 perf-pill-primary px-6 py-2.5 text-xs"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
            Refresh Now
          </button>
        </div>
        <PerformanceStepFooter currentStep="fanout" />
      </PageContainer>
    );
  }

  const sliderFanOut = simOverride ? simOverride.fanOutCount : liveAnalysis.directFanOutCount;
  const sliderDepth = simOverride ? simOverride.maxDepth : Math.max(1, liveAnalysis.maxDependencyDepth);
  const sliderGateway = simOverride ? simOverride.gatewayMode : liveAnalysis.isApiGateway;
  const serviceIds = phase3Data.map((s) => s.serviceId);

  const diagnosis = analyzeBottleneck(activeAnalysis);
  const recommendations = generateOptimizationRecommendations(activeAnalysis, diagnosis);
  const clusterTargetNodes = collectClusterTargetNodes(phase3Data);
  const effectiveRippleTarget =
    rippleTargetNode && clusterTargetNodes.some((n) => n.id === rippleTargetNode)
      ? rippleTargetNode
      : diagnosis.slowestDownstreamHop?.serviceId ||
        activeAnalysis.downstreamServices[0] ||
        activeAnalysis.serviceId;
  const blastRadius = computeBlastRadius(phase3Data, effectiveRippleTarget, rippleScenario);
  const clusterRiskRows = buildClusterRiskTable(phase3Data);

  const toneBadgeClasses = (tone: 'emerald' | 'sky' | 'amber' | 'rose') => {
    switch (tone) {
      case 'emerald':
        return 'border-emerald-500/30 bg-emerald-500/12 text-emerald-300';
      case 'amber':
        return 'border-amber-500/30 bg-amber-500/12 text-amber-300';
      case 'rose':
        return 'border-rose-500/30 bg-rose-500/12 text-rose-300';
      default:
        return 'border-sky-500/30 bg-sky-500/12 text-sky-300';
    }
  };

  const hopBarColors = [
    'bg-[#F5C451]',
    'bg-[#60A5FA]',
    'bg-[#FB923C]',
    'bg-violet-400',
    'bg-emerald-400',
    'bg-rose-400',
  ];

  const handleTestRippleNode = (nodeId: string) => {
    setRippleTargetNode(nodeId);
    const el = document.getElementById('blast-radius-section');
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  };

  return (
    <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
      {/* Unified Pipeline Flow Header */}
      <PerformanceFlowHeader
        currentStep="fanout"
        services={serviceIds}
        selectedService={selectedServiceId}
        onSelectService={handleSelectService}
        onAddService={handleAddService}
      />

      {/* Editorial Hero Shell */}
      <section className="perf-shell p-7 sm:p-10 lg:p-12 space-y-6">
        <ShellBackdropArc />

        <div className="relative z-10 flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <span className="perf-eyebrow">Service Dependencies &amp; Bottlenecks · 40% Weight</span>
            <EditorialNodesDoodle />
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-[11px] font-medium text-emerald-300">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
              Live Connection Map
            </span>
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
              onClick={() => fetchLiveTopology(selectedServiceId || undefined)}
              disabled={isRefreshing}
              className="perf-pill-primary px-5 py-2 text-xs"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
              Refresh Live Topology
            </button>
          </div>
        </div>

        <div className="relative z-10 space-y-3 max-w-2xl">
          <h1 className="text-3xl sm:text-4xl lg:text-[42px] font-medium tracking-[-0.03em] leading-[1.15] text-zinc-100">
            Service{' '}
            <EditorialHighlight accent="perf" underline="wave">
              connections
            </EditorialHighlight>{' '}
            &amp; request{' '}
            <EditorialHighlight accent="blue" underline="none">
              chains
            </EditorialHighlight>
            .
          </h1>
          <p className="text-[15px] leading-[1.7] text-zinc-400">
            Shows how services rely on each other to fulfill requests and highlights long or crowded call chains that can slow down responses.
          </p>
        </div>
      </section>

      {/* When the selected service has NO live telemetry or running container */}
      {!liveAnalysis.hasTelemetry || liveAnalysis.fanOutLevel === 'NO_DATA' ? (
        <div className="flex flex-col items-center justify-center rounded-[28px] border border-amber-500/25 bg-amber-500/[0.05] p-14 text-center">
          <AlertTriangle className="h-10 w-10 text-amber-400" />
          <h3 className="mt-4 font-serif-editorial text-xl font-semibold text-zinc-100">
            No Live Telemetry or Running Container Found for &ldquo;{liveAnalysis.serviceId}&rdquo;
          </h3>
          <p className="mt-2 max-w-lg text-sm leading-relaxed text-zinc-400">
            {liveAnalysis.summary ||
              `Service '${liveAnalysis.serviceId}' was not found in Jaeger traces (:16686), running Docker containers, or Prometheus metrics (:9090).`}
          </p>
          <div className="mt-7 flex flex-wrap items-center justify-center gap-2.5">
            <span className="text-xs text-zinc-500 mr-1">Select an active cluster service:</span>
            {discovered?.applicationServices?.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => handleSelectService(s)}
                className="rounded-full border border-white/[0.12] bg-[#141924] px-3.5 py-1.5 font-mono text-xs text-zinc-200 hover:border-[#60A5FA]/50 transition-colors"
              >
                {s}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <>
          {/* 4 Spacious KPI Cards */}
          <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
            <div className="perf-card perf-card-lift p-6 space-y-4">
              <div className="flex items-center justify-between text-zinc-500">
                <span className="perf-eyebrow">Connection Health</span>
                <ShieldCheck className="h-4 w-4 text-[#FB923C]" />
              </div>
              <div className="flex items-baseline gap-1.5">
                <span
                  className={`text-3xl font-bold tracking-tight font-mono ${
                    diagnosis.healthScore < 50
                      ? 'text-rose-400'
                      : diagnosis.healthScore < 70
                      ? 'text-amber-400'
                      : 'text-emerald-400'
                  }`}
                >
                  {diagnosis.healthScore}
                </span>
                <span className="text-sm font-mono text-zinc-500">/ 100</span>
              </div>
              <div className="flex items-center justify-between gap-2 pt-1">
                {getLevelBadge(activeAnalysis.fanOutLevel)}
                <span className="text-[11px] font-mono text-zinc-500">
                  Pen {activeAnalysis.attenuatedFanOutScore.toFixed(2)}
                </span>
              </div>
            </div>

            <div className="perf-card perf-card-lift p-6 space-y-4">
              <div className="flex items-center justify-between text-zinc-500">
                <span className="perf-eyebrow">End-to-End Wait</span>
                <Zap className="h-4 w-4 text-[#F5C451]" />
              </div>
              <div className="flex items-baseline gap-2">
                <span className="text-3xl font-bold tracking-tight text-[#F5C451] font-mono">
                  {activeAnalysis.criticalPathLatencyMs} ms
                </span>
                <span className="text-xs font-mono text-zinc-500">
                  ({activeAnalysis.amplificationMultiplier}x)
                </span>
              </div>
              <p className="text-xs text-zinc-400 leading-relaxed">
                Starts at {(liveAnalysis.rootSpanLatencyMs || 0).toFixed(1)} ms across {activeAnalysis.maxDependencyDepth}{' '}
                {activeAnalysis.maxDependencyDepth === 1 ? 'layer' : 'layers'}
              </p>
            </div>

            <div className="perf-card perf-card-lift p-6 space-y-4">
              <div className="flex items-center justify-between text-zinc-500">
                <span className="perf-eyebrow">#1 Slowest Step</span>
                <Gauge className="h-4 w-4 text-rose-400" />
              </div>
              <div className="min-w-0">
                <span
                  className="block text-xl font-bold tracking-tight text-zinc-100 font-mono truncate"
                  title={diagnosis.slowestHop?.serviceId || activeAnalysis.serviceId}
                >
                  {diagnosis.slowestHop?.serviceId || activeAnalysis.serviceId}
                </span>
              </div>
              <p className="text-xs text-zinc-400 leading-relaxed">
                {diagnosis.slowestHop ? (
                  <>
                    <strong className="text-[#F5C451] font-mono">
                      {diagnosis.slowestHop.spanDurationMs} ms
                    </strong>{' '}
                    ({diagnosis.slowestHop.sharePercent}% of request work)
                  </>
                ) : (
                  'No slow hop detected'
                )}
              </p>
            </div>

            <div className="perf-card perf-card-lift p-6 space-y-4">
              <div className="flex items-center justify-between text-zinc-500">
                <span className="perf-eyebrow">Call Style</span>
                <Layers className="h-4 w-4 text-[#60A5FA]" />
              </div>
              <div>
                <span
                  className={`inline-flex items-center rounded-full border px-3.5 py-1 text-xs font-semibold ${toneBadgeClasses(
                    diagnosis.execution.tone
                  )}`}
                >
                  {diagnosis.execution.label}
                </span>
              </div>
              <p className="text-xs text-zinc-400 leading-relaxed">
                {activeAnalysis.directFanOutCount} direct{' '}
                {activeAnalysis.directFanOutCount === 1 ? 'call' : 'calls'} ·{' '}
                {activeAnalysis.isApiGateway ? 'API Gateway (0.3x)' : 'Standard Service'}
              </p>
            </div>
          </div>

          {/* 1. Bottleneck Diagnosis & 2. Actionable Fix Suggestions */}
          <div className="grid grid-cols-1 gap-7 lg:grid-cols-12">
            {/* Bottleneck Diagnosis */}
            <div className="perf-card p-6 sm:p-8 lg:col-span-6 space-y-6">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/[0.07] pb-5">
                <div className="space-y-1">
                  <span className="perf-eyebrow">Bottleneck Diagnosis</span>
                  <h2 className="text-lg font-medium flex items-center gap-2 text-zinc-100">
                    <Gauge className="h-4 w-4 text-[#F5C451]" />
                    <span className="font-serif-editorial font-semibold">Where Is the Time Going?</span>
                  </h2>
                </div>
                <span
                  className={`inline-flex items-center rounded-full border px-3 py-1 text-[11px] font-medium ${toneBadgeClasses(
                    diagnosis.execution.tone
                  )}`}
                >
                  {diagnosis.execution.shortLabel}
                </span>
              </div>

              <div className="rounded-2xl border border-[#F5C451]/25 bg-[#F5C451]/[0.05] p-5 space-y-1.5">
                <p className="text-sm font-semibold text-zinc-100">{diagnosis.headline}</p>
                <p className="text-xs leading-relaxed text-zinc-400">
                  {diagnosis.detail}
                </p>
              </div>

              {/* Visual Time-Share Stacked Bar */}
              {diagnosis.hopShares.length > 0 && (
                <div className="space-y-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-medium text-zinc-300">
                      Time share across each step
                    </span>
                    <span className="font-mono text-[11px] text-zinc-500">
                      Click a step to test failure ripple
                    </span>
                  </div>

                  <div className="flex h-3 w-full overflow-hidden rounded-full bg-white/[0.06]">
                    {diagnosis.hopShares.map((hop, idx) => (
                      <button
                        key={hop.id}
                        type="button"
                        onClick={() => handleTestRippleNode(hop.serviceId)}
                        style={{ width: `${Math.max(4, hop.sharePercent)}%` }}
                        className={`${
                          hopBarColors[idx % hopBarColors.length]
                        } h-full transition-opacity hover:opacity-80 cursor-pointer border-r border-[#090B0F]/60 last:border-r-0`}
                        title={`${hop.serviceId}: ${hop.spanDurationMs} ms (${hop.sharePercent}%) — click to test failure ripple`}
                      />
                    ))}
                  </div>

                  <div className="space-y-2 pt-1">
                    {diagnosis.hopShares.map((hop, idx) => (
                      <button
                        key={hop.id}
                        type="button"
                        onClick={() => handleTestRippleNode(hop.serviceId)}
                        className="w-full flex items-center justify-between rounded-2xl border border-white/[0.08] bg-white/[0.02] px-4 py-3 text-left text-xs hover:border-[#60A5FA]/40 hover:bg-white/[0.04] transition-all"
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <span
                            className={`h-2.5 w-2.5 shrink-0 rounded-full ${
                              hopBarColors[idx % hopBarColors.length]
                            }`}
                          />
                          <span className="font-mono font-semibold text-zinc-100 truncate">
                            {hop.serviceId}
                          </span>
                          {idx === 0 && (
                            <span className="shrink-0 rounded-full bg-[#F5C451]/15 border border-[#F5C451]/35 px-2 py-0.5 text-[10px] font-semibold text-[#F5C451]">
                              #1 Slowest
                            </span>
                          )}
                          {hop.isDatabase && (
                            <span className="shrink-0 rounded-full bg-sky-500/12 border border-sky-500/30 px-2 py-0.5 text-[10px] font-medium text-sky-300">
                              Database
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-3 shrink-0 font-mono">
                          <span className="text-zinc-100 font-semibold">
                            {hop.spanDurationMs} ms
                          </span>
                          <span className="w-10 text-right text-zinc-500">
                            {hop.sharePercent}%
                          </span>
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Execution Style Callout */}
              <div className="perf-inner-tile p-4 flex items-start gap-3">
                <Activity
                  className={`h-4 w-4 shrink-0 mt-0.5 ${
                    diagnosis.execution.isInefficient ? 'text-rose-400' : 'text-emerald-400'
                  }`}
                />
                <div className="text-xs space-y-1">
                  <span className="font-semibold text-zinc-100">
                    Execution pattern: {diagnosis.execution.label}
                  </span>
                  <p className="text-zinc-400 leading-relaxed">
                    {diagnosis.execution.explanation}
                  </p>
                </div>
              </div>
            </div>

            {/* Actionable Fix Suggestions */}
            <div className="perf-card p-6 sm:p-8 lg:col-span-6 space-y-6">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/[0.07] pb-5">
                <div className="space-y-1">
                  <span className="perf-eyebrow">Optimization Playbook</span>
                  <h2 className="text-lg font-medium flex items-center gap-2 text-zinc-100">
                    <Lightbulb className="h-4 w-4 text-emerald-400" />
                    <span className="font-serif-editorial font-semibold">Recommended Fixes &amp; Impact</span>
                  </h2>
                </div>
                <span className="text-xs text-zinc-400">
                  {recommendations.length}{' '}
                  {recommendations.length === 1 ? 'suggestion' : 'suggestions'} for{' '}
                  <strong className="font-mono text-zinc-100">{activeAnalysis.serviceId}</strong>
                </span>
              </div>

              <div className="space-y-4">
                {recommendations.map((rec) => {
                  const priBadge =
                    rec.priority === 'HIGH'
                      ? 'border-rose-500/35 bg-rose-500/12 text-rose-300'
                      : rec.priority === 'MEDIUM'
                      ? 'border-amber-500/35 bg-amber-500/12 text-amber-300'
                      : 'border-emerald-500/35 bg-emerald-500/12 text-emerald-300';

                  const priLabel =
                    rec.priority === 'HIGH'
                      ? 'High Impact'
                      : rec.priority === 'MEDIUM'
                      ? 'Medium Impact'
                      : 'Best Practice';

                  return (
                    <div
                      key={rec.id}
                      className="perf-inner-tile p-5 space-y-3 hover:border-[#60A5FA]/35 transition-colors"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`rounded-full border px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${priBadge}`}
                          >
                            {priLabel}
                          </span>
                          <h4 className="text-sm font-semibold text-zinc-100">{rec.title}</h4>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {rec.estimatedLatencySavedMs !== undefined && (
                            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-300">
                              <Sparkles className="h-2.5 w-2.5" />
                              ~{rec.estimatedLatencySavedMs} ms faster
                            </span>
                          )}
                          {rec.estimatedScoreGainPts !== undefined && (
                            <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-0.5 font-mono text-[10px] font-semibold text-sky-300">
                              +{rec.estimatedScoreGainPts} P-Score pts
                            </span>
                          )}
                        </div>
                      </div>
                      <p className="text-xs leading-relaxed text-zinc-400">
                        {rec.description}
                      </p>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          {/* 3. Failure Ripple / Blast Radius Check Shell */}
          <section id="blast-radius-section" className="perf-shell p-6 sm:p-8 lg:p-10 space-y-6">
            <ShellBackdropArc />

            <div className="relative z-10 flex flex-wrap items-start justify-between gap-4 border-b border-white/[0.07] pb-6">
              <div className="space-y-1.5">
                <span className="perf-eyebrow">Failure Ripple Simulation</span>
                <h2 className="text-xl sm:text-2xl font-medium tracking-tight text-zinc-100 flex items-center gap-2.5">
                  <Flame className="h-5 w-5 text-rose-400" />
                  <span>
                    What happens if a service{' '}
                    <EditorialHighlight accent="perf" underline="none">
                      slows down
                    </EditorialHighlight>
                    ?
                  </span>
                </h2>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {(
                  [
                    { id: 'slow_100', label: '+100 ms Slowdown' },
                    { id: 'slow_300', label: '+300 ms Heavy Lag' },
                    { id: 'outage', label: 'Full Outage (Down)' },
                  ] as { id: RippleScenario; label: string }[]
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setRippleScenario(opt.id)}
                    className={`rounded-full border px-4 py-1.5 text-xs font-medium transition-all ${
                      rippleScenario === opt.id
                        ? opt.id === 'outage'
                          ? 'border-rose-500/60 bg-rose-500/20 text-rose-200 font-semibold'
                          : 'border-[#F5C451]/60 bg-[#F5C451]/15 text-[#F5C451] font-semibold'
                        : 'border-white/[0.1] bg-white/[0.03] text-zinc-400 hover:text-zinc-100'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="relative z-10 space-y-6">
              {/* Target node picker */}
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium text-zinc-400 mr-1">
                  Test disruption on:
                </span>
                {clusterTargetNodes.map((node) => {
                  const isActive = node.id === effectiveRippleTarget;
                  return (
                    <button
                      key={node.id}
                      type="button"
                      onClick={() => setRippleTargetNode(node.id)}
                      className={`inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 font-mono text-xs transition-all ${
                        isActive
                          ? 'border-rose-500/60 bg-rose-500/18 text-rose-200 font-semibold shadow-sm'
                          : 'border-white/[0.09] bg-white/[0.025] text-zinc-400 hover:border-white/[0.2] hover:text-zinc-100'
                      }`}
                    >
                      {node.isDatabase ? (
                        <Database className="h-3 w-3 text-sky-400" />
                      ) : (
                        <Cpu className="h-3 w-3 text-emerald-400" />
                      )}
                      {node.id}
                    </button>
                  );
                })}
              </div>

              {/* Impact Summary Banner */}
              <div
                className={`rounded-[20px] border p-6 flex flex-wrap items-center justify-between gap-6 ${
                  blastRadius.severity === 'CRITICAL' || blastRadius.severity === 'HIGH'
                    ? 'border-rose-500/30 bg-rose-500/[0.08]'
                    : blastRadius.severity === 'MODERATE'
                    ? 'border-amber-500/30 bg-amber-500/[0.08]'
                    : 'border-emerald-500/30 bg-emerald-500/[0.08]'
                }`}
              >
                <div className="space-y-2 max-w-3xl">
                  <span
                    className={`inline-block rounded-full px-3 py-0.5 text-[10px] font-bold uppercase tracking-wider ${
                      blastRadius.severity === 'CRITICAL' || blastRadius.severity === 'HIGH'
                        ? 'bg-rose-500/20 text-rose-300'
                        : blastRadius.severity === 'MODERATE'
                        ? 'bg-amber-500/20 text-amber-300'
                        : 'bg-emerald-500/20 text-emerald-300'
                    }`}
                  >
                    {blastRadius.severity} Blast Radius · {blastRadius.impactPercent}% of Cluster
                  </span>
                  <p className="text-base font-semibold text-zinc-100">{blastRadius.summary}</p>
                  <p className="text-xs text-zinc-300 leading-relaxed">{blastRadius.mitigationHint}</p>
                </div>

                <div className="flex items-center gap-6 font-mono">
                  <div className="text-center">
                    <div className="text-3xl font-bold text-rose-400">
                      {blastRadius.impactedServices.length}
                    </div>
                    <div className="text-[10px] uppercase tracking-wider text-zinc-400 mt-1">Impacted</div>
                  </div>
                  <div className="h-10 w-px bg-white/[0.1]" />
                  <div className="text-center">
                    <div className="text-3xl font-bold text-emerald-400">
                      {blastRadius.unaffectedServices.length}
                    </div>
                    <div className="text-[10px] uppercase tracking-wider text-zinc-400 mt-1">Isolated</div>
                  </div>
                </div>
              </div>

              {/* Affected vs Unaffected Services */}
              <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
                <div className="lg:col-span-8 space-y-3">
                  <div className="perf-eyebrow">
                    Affected Services ({blastRadius.impactedServices.length})
                  </div>
                  {blastRadius.impactedServices.length === 0 ? (
                    <div className="rounded-2xl border border-emerald-500/25 bg-emerald-500/[0.06] p-5 text-xs text-emerald-300 flex items-center gap-2.5">
                      <CheckCircle2 className="h-4 w-4 shrink-0" />
                      No monitored services depend on {blastRadius.targetNode}. Any slowdown stays isolated.
                    </div>
                  ) : (
                    <div className="space-y-2.5">
                      {blastRadius.impactedServices.map((row) => (
                        <div
                          key={row.serviceId}
                          className="perf-inner-tile flex flex-wrap items-center justify-between gap-3 px-4 py-3.5 text-xs"
                        >
                          <div className="flex items-center gap-2.5">
                            <span
                              className={`rounded-full border px-2.5 py-0.5 text-[10px] font-semibold uppercase ${
                                row.impactType === 'DIRECT'
                                  ? 'border-rose-500/35 bg-rose-500/12 text-rose-300'
                                  : 'border-amber-500/35 bg-amber-500/12 text-amber-300'
                              }`}
                            >
                              {row.hopsAway === 0
                                ? 'Origin'
                                : row.impactType === 'DIRECT'
                                ? 'Direct Caller'
                                : `Cascaded via ${row.viaService}`}
                            </span>
                            <button
                              type="button"
                              onClick={() => handleSelectService(row.serviceId)}
                              className="font-mono font-semibold text-zinc-100 hover:text-[#60A5FA] hover:underline"
                            >
                              {row.serviceId}
                            </button>
                          </div>

                          <div className="font-mono">
                            {row.projectedLatencyMs === null ? (
                              <span className="font-semibold text-rose-400">
                                Request Fails / Blocked
                              </span>
                            ) : (
                              <span className="text-zinc-400">
                                {row.currentLatencyMs} ms →{' '}
                                <strong className="text-[#F5C451]">
                                  {row.projectedLatencyMs} ms
                                </strong>
                                {row.percentIncrease !== null && (
                                  <span className="ml-1.5 text-rose-400">
                                    (+{row.percentIncrease}%)
                                  </span>
                                )}
                              </span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="lg:col-span-4 space-y-3">
                  <div className="perf-eyebrow">
                    Unaffected / Isolated ({blastRadius.unaffectedServices.length})
                  </div>
                  <div className="perf-inner-tile p-4 min-h-[92px]">
                    {blastRadius.unaffectedServices.length === 0 ? (
                      <p className="text-xs text-rose-300">
                        All monitored services are impacted by {blastRadius.targetNode}.
                      </p>
                    ) : (
                      <div className="flex flex-wrap gap-2">
                        {blastRadius.unaffectedServices.map((svc) => (
                          <span
                            key={svc}
                            className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 font-mono text-[11px] text-emerald-300"
                          >
                            <CheckCircle2 className="h-3 w-3" />
                            {svc}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </section>

          {/* 4. All-Services Risk Comparison Table */}
          <div className="perf-card overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] px-6 py-5 sm:px-8">
              <div className="space-y-1">
                <span className="perf-eyebrow">Cluster Ranking</span>
                <h2 className="text-lg font-medium flex items-center gap-2 text-zinc-100">
                  <GitBranch className="h-4 w-4 text-[#FB923C]" />
                  All-Services Connection Health Comparison
                </h2>
              </div>
              <span className="text-xs text-zinc-500">
                Ranked from highest risk to healthiest · click any service to inspect
              </span>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-white/[0.07] bg-white/[0.02] text-[11px] uppercase tracking-wider text-zinc-500">
                  <tr>
                    <th className="px-6 py-4 font-medium">Service</th>
                    <th className="px-6 py-4 font-medium">Connection Health</th>
                    <th className="px-6 py-4 font-medium">Slowest Step</th>
                    <th className="px-6 py-4 font-medium">Total Wait Time</th>
                    <th className="px-6 py-4 font-medium">Call Style</th>
                    <th className="px-6 py-4 font-medium">Status</th>
                    <th className="px-6 py-4 font-medium text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05]">
                  {clusterRiskRows.map((row) => {
                    const isSelected = row.serviceId === selectedServiceId;
                    return (
                      <tr
                        key={row.serviceId}
                        onClick={() => handleSelectService(row.serviceId)}
                        className={`cursor-pointer transition-colors ${
                          isSelected
                            ? 'bg-[#2563EB]/[0.09]'
                            : 'hover:bg-white/[0.025]'
                        }`}
                      >
                        <td className="px-6 py-4 font-mono font-semibold text-zinc-100">
                          <div className="flex items-center gap-2">
                            <span>{row.serviceId}</span>
                            {row.isApiGateway && (
                              <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[10px] font-sans font-medium text-sky-300">
                                Gateway
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-6 py-4">
                          {row.hasTelemetry ? (
                            <div className="flex items-center gap-3">
                              <span
                                className={`font-mono font-bold w-12 ${
                                  row.healthScore < 50
                                    ? 'text-rose-400'
                                    : row.healthScore < 70
                                    ? 'text-amber-400'
                                    : 'text-emerald-400'
                                }`}
                              >
                                {row.healthScore}/100
                              </span>
                              <div className="h-1.5 w-20 rounded-full bg-white/[0.06] overflow-hidden">
                                <div
                                  className={`h-full rounded-full ${
                                    row.healthScore < 50
                                      ? 'bg-rose-400'
                                      : row.healthScore < 70
                                      ? 'bg-amber-400'
                                      : 'bg-emerald-400'
                                  }`}
                                  style={{ width: `${row.healthScore}%` }}
                                />
                              </div>
                            </div>
                          ) : (
                            <span className="text-zinc-500">--</span>
                          )}
                        </td>
                        <td className="px-6 py-4 font-mono text-zinc-400">
                          {row.hasTelemetry ? (
                            <span>
                              <strong className="text-zinc-100">{row.slowestHopName}</strong>{' '}
                              <span className="text-[#F5C451]">({row.slowestHopMs} ms)</span>
                            </span>
                          ) : (
                            '--'
                          )}
                        </td>
                        <td className="px-6 py-4 font-mono font-semibold text-zinc-100">
                          {row.hasTelemetry ? `${row.criticalPathLatencyMs} ms` : '--'}
                        </td>
                        <td className="px-6 py-4">
                          {row.hasTelemetry ? (
                            <span
                              className={`inline-flex rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${toneBadgeClasses(
                                row.execution.tone
                              )}`}
                            >
                              {row.execution.shortLabel}
                            </span>
                          ) : (
                            <span className="text-zinc-500">--</span>
                          )}
                        </td>
                        <td className="px-6 py-4">{getLevelBadge(row.fanOutLevel)}</td>
                        <td className="px-6 py-4 text-right">
                          <span
                            className={`inline-flex items-center gap-1 font-medium ${
                              isSelected ? 'text-[#60A5FA]' : 'text-zinc-400'
                            }`}
                          >
                            {isSelected ? 'Viewing' : 'Inspect'}
                            <ArrowUpRight className="h-3.5 w-3.5" />
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Live Distributed Trace / Container Request Chain Visualization */}
          <div className="perf-card p-6 sm:p-8 space-y-6">
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-white/[0.07] pb-5">
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2.5">
                  <span className="perf-eyebrow">Live Call Tree</span>
                  {getSourceBadge(liveAnalysis.telemetrySource, liveAnalysis.traceId)}
                </div>
                <h2 className="text-xl font-medium flex items-center gap-2.5 text-zinc-100">
                  <Network className="h-5 w-5 text-[#60A5FA]" />
                  <span>
                    Request Chain Map{' '}
                    <span className="font-serif-editorial font-semibold text-[#60A5FA]">
                      ({liveAnalysis.serviceId})
                    </span>
                  </span>
                </h2>
              </div>
              <span className="text-xs font-mono text-zinc-400 max-w-md text-right">
                {activeAnalysis.summary}
              </span>
            </div>

            <div className="space-y-4">
              {liveAnalysis.callTreeTopology.map((node) => {
                const indentPx = (node.depth - 1) * 32;
                const widthPercent = Math.min(
                  100,
                  Math.max(
                    10,
                    (node.spanDurationMs / Math.max(0.5, liveAnalysis.criticalPathLatencyMs)) * 100
                  )
                );
                const isDb =
                  node.role.toLowerCase().includes('database') ||
                  node.role.toLowerCase().includes('persistence') ||
                  node.role.toLowerCase().includes('cache');
                const isSlowest = diagnosis.slowestHop?.id === node.id;

                return (
                  <div
                    key={node.id}
                    style={{ marginLeft: `${indentPx}px` }}
                    className={`rounded-2xl border p-5 transition-all ${
                      isSlowest
                        ? 'border-[#F5C451]/45 bg-[#F5C451]/[0.05]'
                        : 'border-white/[0.08] bg-white/[0.02] hover:border-[#60A5FA]/40'
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-2.5">
                        <span className="rounded-full bg-[#FB923C]/15 border border-[#FB923C]/35 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[#FB923C]">
                          Hop {node.depth}
                        </span>
                        {isDb ? (
                          <Database className="h-4 w-4 text-sky-400" />
                        ) : (
                          <Cpu className="h-4 w-4 text-emerald-400" />
                        )}
                        <span className="font-mono text-sm font-bold text-zinc-100">
                          {node.serviceId}
                        </span>
                        <span className="text-xs text-zinc-500">({node.role})</span>
                        {isSlowest && (
                          <span className="rounded-full bg-[#F5C451]/15 border border-[#F5C451]/35 px-2.5 py-0.5 text-[10px] font-bold text-[#F5C451]">
                            #1 Slowest Hop
                          </span>
                        )}
                        {node.parentServiceId && (
                          <span className="inline-flex items-center gap-1 text-[11px] font-mono text-zinc-500">
                            ← called by{' '}
                            <strong className="text-zinc-300">{node.parentServiceId}</strong>
                          </span>
                        )}
                      </div>

                      <div className="flex items-center gap-3 font-mono text-xs">
                        {node.childrenServiceIds.length > 0 && (
                          <span className="inline-flex items-center gap-1 text-sky-400">
                            Calls: {node.childrenServiceIds.join(', ')}{' '}
                            <ArrowRight className="h-3 w-3" />
                          </span>
                        )}
                        <span className="font-bold text-[#F5C451]">{node.spanDurationMs} ms</span>
                        <button
                          type="button"
                          onClick={() => handleTestRippleNode(node.serviceId)}
                          className="rounded-full border border-white/[0.12] bg-[#0B0F17] px-3 py-1 font-sans text-[11px] font-medium text-zinc-300 hover:border-rose-400/50 hover:text-rose-300 transition-colors"
                        >
                          Test Ripple
                        </button>
                      </div>
                    </div>

                    <div className="mt-4 h-2 w-full rounded-full bg-white/[0.06] overflow-hidden">
                      <div
                        className={`h-full rounded-full transition-all duration-500 ${
                          isSlowest
                            ? 'bg-[#F5C451]'
                            : node.depth === 1
                            ? 'bg-[#FB923C]'
                            : 'bg-[#60A5FA]'
                        }`}
                        style={{ width: `${widthPercent}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Collapsible Advanced What-If Topology & Attenuation Simulator */}
          <div className="perf-card p-6 sm:p-7">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <button
                type="button"
                onClick={() => setShowSimulator((v) => !v)}
                className="flex items-center gap-2.5 text-sm font-semibold text-zinc-100 hover:text-[#60A5FA] transition-colors"
              >
                <Sliders className="h-4 w-4 text-[#60A5FA]" />
                <span>Advanced: What-If Connection Score Simulator</span>
                {simOverride && (
                  <span className="rounded-full bg-[#F5C451]/15 border border-[#F5C451]/35 px-2.5 py-0.5 text-[11px] font-mono text-[#F5C451]">
                    Simulation Active
                  </span>
                )}
                {showSimulator ? (
                  <ChevronUp className="h-4 w-4 text-zinc-500" />
                ) : (
                  <ChevronDown className="h-4 w-4 text-zinc-500" />
                )}
              </button>
              <div className="flex items-center gap-3">
                {simOverride && (
                  <button
                    type="button"
                    onClick={() => setSimOverride(null)}
                    className="perf-pill-secondary px-4 py-1.5 text-xs"
                  >
                    <RotateCcw className="h-3 w-3" />
                    Reset to Live Data
                  </button>
                )}
              </div>
            </div>

            {showSimulator && (
              <div className="mt-6 border-t border-white/[0.07] pt-6">
                <div className="grid grid-cols-1 gap-7 md:grid-cols-3">
                  <div className="perf-inner-tile p-5 space-y-3">
                    <div className="flex justify-between text-xs">
                      <span className="font-medium text-zinc-200">Direct Downstream Calls</span>
                      <span className="font-mono font-bold text-[#FB923C]">
                        {sliderFanOut} services
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={8}
                      step={1}
                      value={sliderFanOut}
                      onChange={(e) => {
                        const val = Number(e.target.value);
                        setSimOverride({
                          fanOutCount: val,
                          maxDepth: sliderDepth,
                          gatewayMode: sliderGateway,
                        });
                      }}
                      className="w-full accent-[#FB923C] cursor-pointer"
                    />
                    <p className="text-[11px] text-zinc-500">
                      Live value: {liveAnalysis.directFanOutCount} direct calls (+0.15 raw penalty each)
                    </p>
                  </div>

                  <div className="perf-inner-tile p-5 space-y-3">
                    <div className="flex justify-between text-xs">
                      <span className="font-medium text-zinc-200">Max Request Chain Depth</span>
                      <span className="font-mono font-bold text-[#60A5FA]">Level {sliderDepth}</span>
                    </div>
                    <input
                      type="range"
                      min={1}
                      max={6}
                      step={1}
                      value={sliderDepth}
                      onChange={(e) => {
                        const val = Number(e.target.value);
                        setSimOverride({
                          fanOutCount: sliderFanOut,
                          maxDepth: val,
                          gatewayMode: sliderGateway,
                        });
                      }}
                      className="w-full accent-[#60A5FA] cursor-pointer"
                    />
                    <p className="text-[11px] text-zinc-500">
                      Live value: Depth {liveAnalysis.maxDependencyDepth} (+0.10 penalty per hop &gt; 1)
                    </p>
                  </div>

                  <div className="perf-inner-tile p-5 space-y-3">
                    <div className="flex justify-between text-xs">
                      <span className="font-medium text-zinc-200">Service Role</span>
                      <span className="font-mono font-bold text-emerald-400">
                        {sliderGateway ? 'API Gateway (0.3x)' : 'Microservice (1.0x)'}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setSimOverride({
                          fanOutCount: sliderFanOut,
                          maxDepth: sliderDepth,
                          gatewayMode: !sliderGateway,
                        });
                      }}
                      className={`w-full rounded-full border px-4 py-2 text-xs font-mono font-semibold transition-all ${
                        sliderGateway
                          ? 'border-sky-500/45 bg-sky-500/15 text-sky-300'
                          : 'border-white/[0.1] bg-white/[0.03] text-zinc-300 hover:text-white'
                      }`}
                    >
                      {sliderGateway
                        ? '✓ API Gateway Attenuation (0.3x)'
                        : 'Enable API Gateway Attenuation'}
                    </button>
                    <p className="text-[11px] text-zinc-500">
                      Reduces penalty by 70% for legitimate edge routing gateways
                    </p>
                  </div>
                </div>
              </div>
            )}
          </div>
        </>
      )}

      {/* Bottom Step Navigation Footer */}
      <PerformanceStepFooter currentStep="fanout" />
    </PageContainer>
  );
};
