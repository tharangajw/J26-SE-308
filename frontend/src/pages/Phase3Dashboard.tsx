import React, { useState, useEffect } from 'react';
import {
  Activity,
  Cpu,
  Server,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Box,
  Layers,
  GitPullRequest,
  ArrowRight,
  ShieldAlert,
  ShieldCheck,
  Network,
  Terminal,
  Gauge,
  RefreshCw,
  ServerOff,
  Play
} from 'lucide-react';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip as RechartsTooltip,
  ResponsiveContainer,
  Cell,
  Legend
} from 'recharts';

export interface ServiceRuntime {
  service: string;
  podRestarts: number;      // Feature 10
  cpuSpikePct: number;
  memSpikePct: number;
  errorRatePct: number;     // Feature 9
  http4xxCount?: number;
  http5xxCount?: number;
  maxCallDepth: number;     // Feature 7
  syncCallCount: number;    // Feature 8
  cscore?: number;
  status: 'Healthy' | 'Degraded' | 'Critical';
  sandboxId?: string;
  evaluatedAt?: string;
}

export interface TraceSpan {
  spanId: string;
  traceId?: string;
  service: string;
  operation: string;
  durationMs: number;
  depth: number;
  type: 'SYNC_HTTP' | 'DB_QUERY' | 'INTERNAL' | string;
  status: 'OK' | 'ERROR' | string;
}

interface FeatureVector {
  commitFreq: number;
  coDeployRate: number;
  couplingIndex: number;
  apiDiff: number;
  consumers: number;
  blastRadius: number;
  maxCallDepth: number;
  syncCallCount: number;
  errorRatePct: number;
  podRestarts: number;
}

interface Phase3DashboardResponse {
  hasCanaryData: boolean;
  latest: {
    service: string;
    sandboxId: string;
    prNumber: number | null;
    cscore: number;
    threshold: number;
    decision: 'PROCEED' | 'ABORT';
    evaluatedAt: string;
    featureVector: FeatureVector;
  } | null;
  canaryRuns: any[];
  services: ServiceRuntime[];
  traceSpans: TraceSpan[];
  summary: {
    totalPodRestarts: number;
    avgCpuSpike: number;
    avgErrorRate: number;
    maxClusterDepth: number;
    totalSyncCalls: number;
    overallRuntimeStatus: 'NOMINAL' | 'WARNING' | 'CRITICAL' | string;
  };
  liveLogs?: {
    logs: { time: string; level: string; message: string }[];
  };
}

const EMPTY_VECTOR: FeatureVector = {
  commitFreq: 0,
  coDeployRate: 0,
  couplingIndex: 0,
  apiDiff: 0,
  consumers: 0,
  blastRadius: 0,
  maxCallDepth: 0,
  syncCallCount: 0,
  errorRatePct: 0,
  podRestarts: 0,
};

const CANARY_TEST_PAYLOADS: Record<string, { label: string; payload: any }> = {
  healthy: {
    label: 'Healthy Canary',
    payload: {
      service_name: 'order-service',
      pr_number: 32,
      sandbox_id: 'kind-canary-healthy',
      phase1: { commit_freq: 3.0, co_deploy_rate: 0.05 },
      phase2: { api_changes: 0, downstream_count: 1 },
      spans: [
        { traceId: 'tr-101', spanId: 'sp-1', parentSpanId: '', service: 'gateway', operation: 'GET /api/orders', durationMs: 28, type: 'SYNC_HTTP', status: 'OK' },
        { traceId: 'tr-101', spanId: 'sp-2', parentSpanId: 'sp-1', service: 'order-service', operation: 'GET /orders', durationMs: 16, type: 'INTERNAL', status: 'OK' },
      ],
      prometheus: { cpu_spike_pct: 18.5, mem_spike_pct: 32.0, error_rate_pct: 0.1, pod_restarts: 0 },
    },
  },
  pod_crash: {
    label: 'Pod Crash / OOM',
    payload: {
      service_name: 'order-service',
      pr_number: 33,
      sandbox_id: 'kind-canary-oom',
      phase1: { commit_freq: 12.0, co_deploy_rate: 0.65 },
      phase2: { api_changes: 0, downstream_count: 1 },
      spans: [
        { traceId: 'tr-201', spanId: 'sp-1', parentSpanId: '', service: 'gateway', operation: 'POST /api/orders', durationMs: 1420, type: 'SYNC_HTTP', status: 'ERROR' },
        { traceId: 'tr-201', spanId: 'sp-2', parentSpanId: 'sp-1', service: 'order-service', operation: 'POST /orders (OOMKilled)', durationMs: 1395, type: 'INTERNAL', status: 'ERROR' },
        { traceId: 'tr-201', spanId: 'sp-3', parentSpanId: 'sp-2', service: 'book-service', operation: 'GET /books/:id', durationMs: 1250, type: 'SYNC_HTTP', status: 'ERROR' },
      ],
      prometheus: { cpu_spike_pct: 82.5, mem_spike_pct: 96.4, error_rate_pct: 8.4, pod_restarts: 6 },
    },
  },
  deep_trace_cascade: {
    label: 'N+1 Trace Cascade',
    payload: {
      service_name: 'order-service',
      pr_number: 34,
      sandbox_id: 'kind-canary-nplus1',
      phase1: { commit_freq: 14.0, co_deploy_rate: 0.72 },
      phase2: { api_changes: 0, downstream_count: 2 },
      spans: [
        { traceId: 'tr-301', spanId: 'sp-1', parentSpanId: '', service: 'gateway', operation: 'POST /api/checkout', durationMs: 2200, type: 'SYNC_HTTP', status: 'OK' },
        { traceId: 'tr-301', spanId: 'sp-2', parentSpanId: 'sp-1', service: 'order-service', operation: 'CheckoutHandler', durationMs: 2150, type: 'INTERNAL', status: 'OK' },
        { traceId: 'tr-301', spanId: 'sp-3', parentSpanId: 'sp-2', service: 'inventory-service', operation: 'GET /stock/1', durationMs: 310, type: 'SYNC_HTTP', status: 'OK' },
        { traceId: 'tr-301', spanId: 'sp-4', parentSpanId: 'sp-3', service: 'pricing-service', operation: 'GET /price/1', durationMs: 290, type: 'SYNC_HTTP', status: 'OK' },
        { traceId: 'tr-301', spanId: 'sp-5', parentSpanId: 'sp-4', service: 'discount-service', operation: 'GET /discount/1', durationMs: 240, type: 'SYNC_HTTP', status: 'OK' },
        { traceId: 'tr-301', spanId: 'sp-6', parentSpanId: 'sp-5', service: 'tax-service', operation: 'GET /tax/calc', durationMs: 180, type: 'SYNC_HTTP', status: 'ERROR' },
        { traceId: 'tr-301', spanId: 'sp-7', parentSpanId: 'sp-2', service: 'book-service', operation: 'GET /books/batch-1', durationMs: 110, type: 'SYNC_HTTP', status: 'OK' },
        { traceId: 'tr-301', spanId: 'sp-8', parentSpanId: 'sp-2', service: 'book-service', operation: 'GET /books/batch-2', durationMs: 115, type: 'SYNC_HTTP', status: 'OK' },
        { traceId: 'tr-301', spanId: 'sp-9', parentSpanId: 'sp-2', service: 'book-service', operation: 'GET /books/batch-3', durationMs: 120, type: 'SYNC_HTTP', status: 'ERROR' },
        { traceId: 'tr-301', spanId: 'sp-10', parentSpanId: 'sp-2', service: 'user-service', operation: 'GET /users/profile', durationMs: 95, type: 'SYNC_HTTP', status: 'OK' },
      ],
      prometheus: { cpu_spike_pct: 91.0, mem_spike_pct: 84.0, error_rate_pct: 5.2, pod_restarts: 2 },
    },
  },
};

export const Phase3Dashboard: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  const [backendConnected, setBackendConnected] = useState<boolean | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [simulating, setSimulating] = useState<string | null>(null);
  const [data, setData] = useState<Phase3DashboardResponse | null>(null);

  const fetchData = async () => {
    setRetrying(true);
    try {
      const response = await fetch('http://127.0.0.1:8000/api/phase3/dashboard');
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const json: Phase3DashboardResponse = await response.json();
      setBackendConnected(true);
      setData(json);
    } catch {
      setBackendConnected(false);
    } finally {
      setRetrying(false);
    }
  };

  useEffect(() => {
    fetchData();
    const interval = setInterval(fetchData, 3000);
    return () => clearInterval(interval);
  }, []);

  const triggerCanaryScenario = async (key: string) => {
    const item = CANARY_TEST_PAYLOADS[key];
    if (!item) return;
    setSimulating(key);
    try {
      await fetch('http://127.0.0.1:8000/v1/telemetry', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(item.payload),
      });
      await fetchData();
    } catch {
      setBackendConnected(false);
    } finally {
      setSimulating(null);
    }
  };

  const latest = data?.latest;
  const featureVector = latest?.featureVector ?? EMPTY_VECTOR;
  const services = data?.services ?? [];
  const traceSpans = data?.traceSpans ?? [];
  const summary = data?.summary ?? {
    totalPodRestarts: 0,
    avgCpuSpike: 0,
    avgErrorRate: 0,
    maxClusterDepth: 0,
    totalSyncCalls: 0,
    overallRuntimeStatus: 'NOMINAL',
  };
  const liveLogs = data?.liveLogs?.logs ?? [];
  const cscore = latest?.cscore ?? 0;
  const threshold = latest?.threshold ?? 40.5;
  const decision = latest?.decision ?? 'PROCEED';

  const prCommentReason = latest
    ? decision === 'PROCEED'
      ? `Canary Deployment Passed for ${latest.service}: C-Score ${cscore.toFixed(2)}% <= ${threshold}% gate (Max Call Depth: ${featureVector.maxCallDepth}, Sync Calls: ${featureVector.syncCallCount}, Pod Restarts: ${featureVector.podRestarts}, Error Rate: ${featureVector.errorRatePct}%).`
      : `Deployment Blocked for ${latest.service}: C-Score ${cscore.toFixed(2)}% exceeded the ${threshold}% threshold (Max Call Depth: ${featureVector.maxCallDepth}, Sync Calls: ${featureVector.syncCallCount}, Pod Restarts: ${featureVector.podRestarts}, Error Rate: ${featureVector.errorRatePct}%).`
    : 'Awaiting Phase 3 canary sandbox telemetry ingestion via POST /v1/telemetry.';

  const vectorItems = [
    { idx: 1, phase: 'P1', name: 'CommitFreq', val: featureVector.commitFreq, color: 'text-blue-400' },
    { idx: 2, phase: 'P1', name: 'CoDeploy', val: featureVector.coDeployRate, color: 'text-blue-400' },
    { idx: 3, phase: 'P1', name: 'CouplingIdx', val: featureVector.couplingIndex, color: 'text-blue-400' },
    { idx: 4, phase: 'P2', name: 'APIDiff', val: featureVector.apiDiff, color: 'text-purple-400' },
    { idx: 5, phase: 'P2', name: 'Consumers', val: featureVector.consumers, color: 'text-purple-400' },
    { idx: 6, phase: 'P2', name: 'BlastRadius', val: featureVector.blastRadius, color: 'text-purple-400' },
    { idx: 7, phase: 'P3', name: 'MaxDepth', val: featureVector.maxCallDepth, color: 'text-amber-400' },
    { idx: 8, phase: 'P3', name: 'SyncCalls', val: featureVector.syncCallCount, color: 'text-amber-400' },
    { idx: 9, phase: 'P3', name: 'ErrorRate', val: `${featureVector.errorRatePct}%`, color: 'text-rose-400' },
    { idx: 10, phase: 'P3', name: 'Restarts', val: featureVector.podRestarts, color: 'text-rose-400' }
  ];

  return (
    <div className={embedded ? "space-y-6" : "h-full bg-background text-text-primary p-4 lg:p-6 overflow-y-auto space-y-6"}>

      {/* Backend Disconnected Banner */}
      {backendConnected === false && (
        <div className="flex items-center gap-3 p-4 rounded-xl border border-rose-500/30 bg-rose-500/10 text-xs">
          <ServerOff className="w-5 h-5 text-rose-400 shrink-0" />
          <div className="flex-1">
            <span className="font-bold text-rose-300">C-Score Backend Engine is Not Connected</span>
            <p className="text-text-secondary mt-0.5">
              Unable to reach Phase 3 Telemetry API at <code className="text-purple-400 font-mono">http://127.0.0.1:8000/api/phase3/dashboard</code>. Start the FastAPI server to view live canary sandbox telemetry.
            </p>
          </div>
          <button
            onClick={fetchData}
            className="px-3 py-1.5 rounded-lg bg-rose-500/20 text-rose-300 hover:bg-rose-500/30 font-medium flex items-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${retrying ? 'animate-spin' : ''}`} />
            Retry
          </button>
        </div>
      )}

      {!embedded && (
      <div className="flex flex-wrap lg:flex-nowrap justify-between items-center bg-surface border border-border rounded-xl p-4 shadow-sm gap-4">
        <div className="flex items-center gap-4">
          <div className="w-12 h-12 bg-amber-500/10 border border-amber-500/20 rounded-xl flex items-center justify-center shadow-[0_0_15px_rgba(245,158,11,0.15)]">
            <Activity className="text-amber-400 w-6 h-6" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="font-bold text-lg text-text-primary tracking-wide">
                Phase 3: Runtime Topology &amp; Infrastructure Monitor
              </h1>
              <span className="text-amber-400 border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 rounded text-xs font-mono">
                Canary Sandbox + Logistic Regression Gate
              </span>
            </div>
            <p className="text-[11px] text-text-muted uppercase tracking-widest mt-1">
              Ephemeral KinD/vcluster Sandbox • OpenTelemetry Collector • Prometheus Metrics • 40.5% Gate
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs bg-surface-secondary/50 px-4 py-2 rounded-lg border border-border/50">
          <div className="flex gap-1.5 items-center">
            <span className="text-text-muted">Sandbox ID:</span>
            <span className="flex items-center gap-1 font-mono text-text-primary">
              <Box className="w-3.5 h-3.5 text-amber-400" /> {latest?.sandboxId || 'k8s-canary-ns'}
            </span>
          </div>
          <div className="flex gap-1.5 items-center">
            <span className="text-text-muted">Ingestion Push:</span>
            <span className="font-mono text-emerald-400">POST /v1/telemetry</span>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <div className={`flex items-center gap-1.5 px-3 py-1.5 rounded-full border text-xs font-semibold ${
            summary.overallRuntimeStatus === 'CRITICAL'
              ? 'border-rose-500/30 bg-rose-500/10 text-rose-400'
              : summary.overallRuntimeStatus === 'WARNING'
              ? 'border-amber-500/30 bg-amber-500/10 text-amber-400'
              : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400'
          }`}>
            <div className={`w-2 h-2 rounded-full ${
              summary.overallRuntimeStatus === 'CRITICAL' ? 'bg-rose-400 animate-ping' : 'bg-emerald-400 animate-pulse'
            }`} />
            <span>{summary.overallRuntimeStatus} SANDBOX</span>
          </div>
        </div>
      </div>
      )}

      {/* ── Canary Sandbox Live Trigger Bar ── */}
      <div className="bg-surface border border-border rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-xs">
          <Play className="w-4 h-4 text-amber-400" />
          <span className="font-semibold text-text-primary">Canary Telemetry Ingestion Test:</span>
          <span className="text-text-muted">Push controlled OTel + Prometheus signals to <code className="text-emerald-400 font-mono">/v1/telemetry</code></span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {Object.entries(CANARY_TEST_PAYLOADS).map(([key, item]) => (
            <button
              key={key}
              onClick={() => triggerCanaryScenario(key)}
              disabled={simulating !== null || backendConnected === false}
              className={`px-3 py-1.5 rounded-lg text-xs font-mono font-medium border transition-colors flex items-center gap-1.5 ${
                key === 'healthy'
                  ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/20'
                  : 'border-rose-500/30 bg-rose-500/10 text-rose-400 hover:bg-rose-500/20'
              } disabled:opacity-50`}
            >
              {simulating === key ? <RefreshCw className="w-3 h-3 animate-spin" /> : <Play className="w-3 h-3" />}
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {/* ── Step-by-Step Phase 3 Architecture Flow Bar (Steps 1 to 5) ── */}
      <div className="bg-surface border border-border rounded-xl p-4">
        <div className="text-[11px] font-mono uppercase tracking-wider text-text-muted mb-3 flex items-center justify-between">
          <span>Phase 3 End-to-End Runtime Execution Flow (5 Stages)</span>
          <span className="text-amber-400">Ephemeral KinD/vcluster • Auto-Teardown • Push Telemetry</span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-5 gap-3 text-xs">
          <div className="p-3 rounded-lg bg-surface-secondary/40 border border-border/60 flex flex-col justify-between">
            <div className="flex items-center justify-between text-blue-400 font-mono text-[10px] font-bold">
              <span>STEP 1</span>
              <Box className="w-3.5 h-3.5" />
            </div>
            <div className="font-semibold text-text-primary mt-1">Ephemeral Sandbox</div>
            <p className="text-[11px] text-text-muted mt-0.5">
              Spins up KinD/vcluster namespace, runs canary, and tears down immediately.
            </p>
          </div>

          <div className="p-3 rounded-lg bg-surface-secondary/40 border border-border/60 flex flex-col justify-between">
            <div className="flex items-center justify-between text-indigo-400 font-mono text-[10px] font-bold">
              <span>STEP 2</span>
              <Network className="w-3.5 h-3.5" />
            </div>
            <div className="font-semibold text-text-primary mt-1">OTel + Prometheus</div>
            <p className="text-[11px] text-text-muted mt-0.5">
              OTel Collector captures trace spans &amp; exports metrics to Prometheus.
            </p>
          </div>

          <div className="p-3 rounded-lg bg-surface-secondary/40 border border-amber-500/30 flex flex-col justify-between">
            <div className="flex items-center justify-between text-amber-400 font-mono text-[10px] font-bold">
              <span>STEP 3</span>
              <Activity className="w-3.5 h-3.5" />
            </div>
            <div className="font-semibold text-text-primary mt-1">Traffic &amp; Faults</div>
            <p className="text-[11px] text-text-muted mt-0.5">
              Smoke/load tests extract Call Depth, Sync Calls, Error Rate &amp; Restarts.
            </p>
          </div>

          <div className="p-3 rounded-lg bg-surface-secondary/40 border border-purple-500/30 flex flex-col justify-between">
            <div className="flex items-center justify-between text-purple-400 font-mono text-[10px] font-bold">
              <span>STEP 4</span>
              <Cpu className="w-3.5 h-3.5" />
            </div>
            <div className="font-semibold text-text-primary mt-1">FastAPI Feature Map</div>
            <p className="text-[11px] text-text-muted mt-0.5">
              Aggregates signals &amp; combines with P1 + P2 into 10-feature vector.
            </p>
          </div>

          <div className={`p-3 rounded-lg border flex flex-col justify-between ${
            decision === 'PROCEED'
              ? 'bg-emerald-500/10 border-emerald-500/30'
              : 'bg-rose-500/10 border-rose-500/30'
          }`}>
            <div className={`flex items-center justify-between font-mono text-[10px] font-bold ${
              decision === 'PROCEED' ? 'text-emerald-400' : 'text-rose-400'
            }`}>
              <span>STEP 5: GATE</span>
              {decision === 'PROCEED' ? <ShieldCheck className="w-3.5 h-3.5" /> : <ShieldAlert className="w-3.5 h-3.5" />}
            </div>
            <div className="font-bold text-text-primary mt-1">
              {decision === 'PROCEED' ? 'PROCEED (Exit 0)' : 'ABORT (Exit 1)'}
            </div>
            <p className="text-[11px] text-text-secondary mt-0.5">
              C-Score: <b>{cscore}</b> / {threshold}% limit
            </p>
          </div>
        </div>
      </div>

      {/* ── Top 4 KPI Cards: Explicit Phase 3 Runtime Features (Feature 7 to Feature 10) ── */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">

        {/* Feature 7: Maximum Call Depth */}
        <div className="bg-surface border border-border rounded-xl p-4 flex flex-col justify-between relative overflow-hidden">
          <div>
            <div className="flex items-center justify-between mb-1">
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-indigo-500/10 text-indigo-400 border border-indigo-500/20 font-bold">
                FEATURE 7 • OTel Traces
              </span>
              <Layers className="w-4 h-4 text-indigo-400" />
            </div>
            <div className="text-xs text-text-muted uppercase tracking-wider font-semibold mt-2">Maximum Call Depth</div>
            <div className={`text-3xl font-bold font-mono tracking-wide mt-1 ${
              featureVector.maxCallDepth > 3 ? 'text-rose-400' : 'text-indigo-400'
            }`}>
              {featureVector.maxCallDepth} <span className="text-sm font-normal text-text-muted">hops</span>
            </div>
          </div>
          <div className="text-[11px] text-text-muted mt-3">
            Trace span depth ({featureVector.maxCallDepth > 3 ? 'High Complexity Risk' : 'Optimal Depth'})
          </div>
        </div>

        {/* Feature 8: Synchronous Call Count */}
        <div className="bg-surface border border-border rounded-xl p-4 flex flex-col justify-between relative overflow-hidden">
          <div>
            <div className="flex items-center justify-between mb-1">
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-purple-500/10 text-purple-400 border border-purple-500/20 font-bold">
                FEATURE 8 • OTel Spans
              </span>
              <Network className="w-4 h-4 text-purple-400" />
            </div>
            <div className="text-xs text-text-muted uppercase tracking-wider font-semibold mt-2">Synchronous Call Count</div>
            <div className={`text-3xl font-bold font-mono tracking-wide mt-1 ${
              featureVector.syncCallCount > 4 ? 'text-rose-400' : 'text-purple-400'
            }`}>
              {featureVector.syncCallCount} <span className="text-sm font-normal text-text-muted">blocking calls</span>
            </div>
          </div>
          <div className="text-[11px] text-text-muted mt-3">
            Sequential HTTP calls ({featureVector.syncCallCount > 4 ? 'N+1 Query Cascade Detected' : 'No N+1 Bottleneck'})
          </div>
        </div>

        {/* Feature 9: HTTP Error Rates */}
        <div className="bg-surface border border-border rounded-xl p-4 flex flex-col justify-between relative overflow-hidden">
          <div>
            <div className="flex items-center justify-between mb-1">
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-amber-500/10 text-amber-400 border border-amber-500/20 font-bold">
                FEATURE 9 • Prometheus
              </span>
              <Gauge className="w-4 h-4 text-amber-400" />
            </div>
            <div className="text-xs text-text-muted uppercase tracking-wider font-semibold mt-2">HTTP 4xx/5xx Error Rate</div>
            <div className={`text-3xl font-bold font-mono tracking-wide mt-1 ${
              featureVector.errorRatePct > 2.0 ? 'text-rose-400' : 'text-emerald-400'
            }`}>
              {featureVector.errorRatePct}%
            </div>
          </div>
          <div className="text-[11px] text-text-muted mt-3">
            Client (4xx) &amp; Server (5xx) failure rate during Canary load
          </div>
        </div>

        {/* Feature 10: Pod Restarts */}
        <div className="bg-surface border border-border rounded-xl p-4 flex flex-col justify-between relative overflow-hidden">
          <div>
            <div className="flex items-center justify-between mb-1">
              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-rose-500/10 text-rose-400 border border-rose-500/20 font-bold">
                FEATURE 10 • Prometheus
              </span>
              <Server className="w-4 h-4 text-rose-400" />
            </div>
            <div className="text-xs text-text-muted uppercase tracking-wider font-semibold mt-2">K8s Pod Restarts</div>
            <div className={`text-3xl font-bold font-mono tracking-wide mt-1 ${
              featureVector.podRestarts > 0 ? 'text-rose-400' : 'text-emerald-400'
            }`}>
              {featureVector.podRestarts} <span className="text-sm font-normal text-text-muted">restarts</span>
            </div>
          </div>
          <div className="text-[11px] text-text-muted mt-3">
            Container CrashLoopBackOff / Memory Leak crashes in Canary
          </div>
        </div>

      </div>

      {/* ── Main Section: Left (Service Matrix + OTel Trace Waterfall + Resource Chart) & Right (Brain + PR Action) ── */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">

        {/* Left Column (8 cols) */}
        <div className="lg:col-span-8 space-y-6">

          {/* 1. Microservice Canary Runtime Health Matrix */}
          <div className="bg-surface border border-border rounded-xl overflow-hidden flex flex-col">
            <div className="p-4 border-b border-border/60 flex items-center justify-between bg-surface-secondary/30">
              <div className="flex items-center gap-2">
                <Server className="w-4 h-4 text-amber-400" />
                <h3 className="text-sm font-semibold text-text-primary">
                  Canary Sandbox Microservice Telemetry Matrix (Features 7–10)
                </h3>
              </div>
              <span className="text-xs text-text-muted font-mono">OTel + Prometheus Live Stream</span>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-border text-[11px] text-text-muted uppercase tracking-wider bg-surface-secondary/40 font-semibold">
                    <th className="py-3 px-4">Microservice</th>
                    <th className="py-3 px-4">Pod Status</th>
                    <th className="py-3 px-4">F7: Max Depth</th>
                    <th className="py-3 px-4">F8: Sync Calls</th>
                    <th className="py-3 px-4">F9: Error Rate</th>
                    <th className="py-3 px-4">F10: Restarts</th>
                    <th className="py-3 px-4 text-right">CPU / RAM</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/40 font-mono">
                  {services.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-8 text-center text-text-muted font-sans text-xs">
                        No canary sandbox runs recorded yet. Trigger a Canary Telemetry Ingestion Test above or run <code className="text-amber-400">run_canary_gate.py</code>.
                      </td>
                    </tr>
                  ) : (
                    services.map((s, idx) => (
                      <tr key={idx} className="hover:bg-surface-secondary/20 transition-colors">
                        <td className="py-3 px-4 font-sans font-medium text-text-primary">
                          <div className="flex items-center gap-2">
                            <Box className="w-3.5 h-3.5 text-amber-400" />
                            <span>{s.service}</span>
                          </div>
                        </td>
                        <td className="py-3 px-4">
                          {s.status === 'Healthy' ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-sans font-semibold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                              <CheckCircle2 className="w-3 h-3" /> Nominal
                            </span>
                          ) : s.status === 'Degraded' ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-sans font-semibold bg-amber-500/10 text-amber-400 border border-amber-500/20">
                              <AlertTriangle className="w-3 h-3" /> Degraded
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-sans font-semibold bg-rose-500/10 text-rose-400 border border-rose-500/20">
                              <XCircle className="w-3 h-3" /> CrashLoop
                            </span>
                          )}
                        </td>
                        <td className="py-3 px-4">
                          <span className={s.maxCallDepth > 3 ? 'text-rose-400 font-bold' : 'text-indigo-400'}>
                            {s.maxCallDepth} levels
                          </span>
                        </td>
                        <td className="py-3 px-4">
                          <span className={s.syncCallCount > 4 ? 'text-rose-400 font-bold' : 'text-purple-400'}>
                            {s.syncCallCount} blocking
                          </span>
                        </td>
                        <td className="py-3 px-4">
                          <span className={s.errorRatePct > 2 ? 'text-rose-400 font-bold' : 'text-emerald-400'}>
                            {s.errorRatePct}%
                          </span>
                        </td>
                        <td className="py-3 px-4">
                          <span className={`font-bold ${s.podRestarts > 0 ? 'text-rose-400' : 'text-emerald-400'}`}>
                            {s.podRestarts}
                          </span>
                        </td>
                        <td className="py-3 px-4 text-right text-text-secondary">
                          {s.cpuSpikePct}% / {s.memSpikePct}%
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            {/* Resource Utilization Bar Chart */}
            {services.length > 0 && (
              <div className="p-4 border-t border-border/60">
                <div className="text-xs font-semibold text-text-primary mb-3 flex items-center justify-between">
                  <span>Canary Container CPU &amp; Memory Pressure (%)</span>
                  <span className="text-[10px] text-text-muted font-mono">Prometheus cAdvisor Metrics</span>
                </div>
                <div className="h-44 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={services} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#262626" vertical={false} />
                      <XAxis dataKey="service" stroke="#737373" fontSize={11} />
                      <YAxis stroke="#737373" fontSize={11} domain={[0, 100]} />
                      <RechartsTooltip
                        contentStyle={{ backgroundColor: '#171717', borderColor: '#262626', borderRadius: '8px', fontSize: '12px' }}
                      />
                      <Legend wrapperStyle={{ fontSize: '11px' }} />
                      <Bar dataKey="cpuSpikePct" radius={[4, 4, 0, 0]} name="CPU Spike %">
                        {services.map((entry, index) => (
                          <Cell key={`cpu-${index}`} fill={entry.cpuSpikePct > 70 ? '#f43f5e' : entry.cpuSpikePct > 40 ? '#f59e0b' : '#10b981'} />
                        ))}
                      </Bar>
                      <Bar dataKey="memSpikePct" radius={[4, 4, 0, 0]} name="Memory Usage %" fill="#6366f1" />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            )}
          </div>

          {/* 2. OpenTelemetry Trace Span Tree Visualizer (Features 7 & 8 Inspector) */}
          <div className="bg-surface border border-border rounded-xl p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Layers className="w-4 h-4 text-indigo-400" />
                <h3 className="text-sm font-semibold text-text-primary">
                  OpenTelemetry Distributed Trace Span Tree (Features 7 &amp; 8 Extraction)
                </h3>
              </div>
              <span className="text-[11px] font-mono text-indigo-400 bg-indigo-500/10 px-2.5 py-0.5 rounded border border-indigo-500/20">
                Max Depth: {featureVector.maxCallDepth} • Sync Calls: {featureVector.syncCallCount}
              </span>
            </div>

            {traceSpans.length === 0 ? (
              <div className="py-6 text-center text-xs text-text-muted border border-dashed border-border rounded-lg">
                No trace spans ingested yet.
              </div>
            ) : (
              <div className="space-y-2">
                {traceSpans.map((span, idx) => (
                  <div
                    key={idx}
                    style={{ marginLeft: `${Math.max(0, (span.depth - 1)) * 20}px` }}
                    className={`p-2.5 rounded-lg border text-xs font-mono flex items-center justify-between transition-all ${
                      span.status === 'ERROR'
                        ? 'bg-rose-500/10 border-rose-500/30 text-rose-300'
                        : 'bg-surface-secondary/50 border-border/60 text-text-primary'
                    }`}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-background/80 border border-border text-text-muted">
                        L{span.depth}
                      </span>
                      <span className="font-bold text-amber-400">{span.service}</span>
                      <ArrowRight className="w-3 h-3 text-text-muted shrink-0" />
                      <span className="truncate">{span.operation}</span>
                    </div>
                    <div className="flex items-center gap-3 shrink-0">
                      <span className={`text-[10px] px-2 py-0.5 rounded border ${
                        span.type === 'SYNC_HTTP'
                          ? 'bg-purple-500/10 border-purple-500/30 text-purple-400'
                          : span.type === 'DB_QUERY'
                          ? 'bg-blue-500/10 border-blue-500/30 text-blue-400'
                          : 'bg-surface border-border text-text-muted'
                      }`}>
                        {span.type}
                      </span>
                      <span className={`font-bold ${span.durationMs > 500 ? 'text-rose-400' : 'text-emerald-400'}`}>
                        {span.durationMs} ms
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 3. Live Phase 3 Ingestion Logs */}
          {liveLogs.length > 0 && (
            <div className="bg-surface border border-border rounded-xl p-4 space-y-2">
              <div className="flex items-center gap-2 text-xs font-semibold text-text-primary">
                <Terminal className="w-4 h-4 text-emerald-400" />
                <span>Live Phase 3 Telemetry &amp; Gate Logs</span>
              </div>
              <div className="bg-black/60 border border-border/60 rounded-lg p-3 font-mono text-[11px] space-y-1 max-h-40 overflow-y-auto">
                {liveLogs.map((l, i) => (
                  <div key={i} className={l.level === 'error' ? 'text-rose-400' : 'text-emerald-400'}>
                    <span className="text-text-muted mr-2">[{l.time}]</span>
                    {l.message}
                  </div>
                ))}
              </div>
            </div>
          )}

        </div>

        {/* Right Column (4 cols): Step 4 Brain (10-Feature Vector) + Step 5 GitHub PR Action */}
        <div className="lg:col-span-4 flex flex-col gap-6">

          {/* 1. Step 4: The Brain — 10-Feature Vector & Logistic Regression Inference */}
          <div className="bg-surface border border-border rounded-xl p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Cpu className="w-4 h-4 text-brand-primary" />
                <span className="text-xs font-bold uppercase tracking-wider text-text-primary">
                  Step 4: The Brain (10-Feature Vector)
                </span>
              </div>
              <span className="text-[10px] font-mono text-brand-primary bg-brand-primary/10 px-2 py-0.5 rounded border border-brand-primary/20">
                logistic_regression.joblib
              </span>
            </div>

            {/* Live Feature Array Display */}
            <div className="p-2.5 rounded-lg bg-background/80 border border-border/60 font-mono text-[11px] text-text-secondary break-all">
              <span className="text-text-muted">// Input Vector X[1..10]:</span>
              <div className="text-amber-400 font-bold mt-1">
                [{featureVector.commitFreq}, {featureVector.coDeployRate}, {featureVector.couplingIndex}, {featureVector.apiDiff}, {featureVector.consumers}, {featureVector.blastRadius}, {featureVector.maxCallDepth}, {featureVector.syncCallCount}, {featureVector.errorRatePct}, {featureVector.podRestarts}]
              </div>
            </div>

            <div className="grid grid-cols-2 gap-1.5 text-[11px] font-mono">
              {vectorItems.map(item => (
                <div key={item.idx} className="flex items-center justify-between px-2.5 py-1.5 rounded bg-surface-secondary/40 border border-border/40">
                  <span className="text-text-muted">
                    F{item.idx} ({item.name}):
                  </span>
                  <span className={`font-bold ${item.color}`}>{item.val}</span>
                </div>
              ))}
            </div>

            {/* C-Score Output Gauge */}
            <div className="pt-2 border-t border-border/50">
              <div className="flex items-center justify-between text-xs mb-1.5">
                <span className="text-text-secondary font-medium">Predicted Architectural Risk (C-Score):</span>
                <span className={`font-mono font-bold text-base ${
                  cscore > threshold ? 'text-rose-400' : 'text-emerald-400'
                }`}>
                  {cscore} / 100
                </span>
              </div>
              <div className="w-full h-2.5 bg-surface-secondary rounded-full overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all duration-500 ${
                    cscore > threshold ? 'bg-rose-500' : 'bg-emerald-500'
                  }`}
                  style={{ width: `${Math.min(100, Math.max(5, cscore))}%` }}
                />
              </div>
              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-text-muted bg-surface-secondary/40 px-2.5 py-1.5 rounded border border-border/40">
                <span>Threshold: <b className="text-rose-400">&gt; {threshold} (HIGH RISK)</b></span>
                <span>ROC-AUC: <b className="text-emerald-400">0.8269</b></span>
                <span>Acc: <b className="text-blue-400">78.81%</b></span>
                <span>Dataset: <b className="text-text-primary">100k</b></span>
              </div>
            </div>
          </div>

          {/* 2. Step 5: Final Decision & Automated GitHub PR Comment */}
          <div className={`rounded-xl p-5 border space-y-3 ${
            decision === 'PROCEED'
              ? 'bg-emerald-500/5 border-emerald-500/30'
              : 'bg-rose-500/5 border-rose-500/30'
          }`}>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <GitPullRequest className={`w-4 h-4 ${decision === 'PROCEED' ? 'text-emerald-400' : 'text-rose-400'}`} />
                <span className="text-xs font-bold uppercase tracking-wider text-text-primary">
                  Step 5: Pipeline Gatekeeper Action
                </span>
              </div>
              <span className={`text-[10px] font-mono font-bold px-2 py-0.5 rounded border ${
                decision === 'PROCEED'
                  ? 'bg-emerald-500/20 text-emerald-400 border-emerald-500/40'
                  : 'bg-rose-500/20 text-rose-400 border-rose-500/40'
              }`}>
                {decision === 'PROCEED' ? 'PASS → DEPLOY PROD' : 'ABORT → BLOCK PR'}
              </span>
            </div>

            <div className="p-3 rounded-lg bg-background/80 border border-border/60 text-xs space-y-1.5">
              <div className="flex items-center gap-1.5 text-[11px] font-mono text-text-muted">
                <Terminal className="w-3.5 h-3.5 text-brand-primary" />
                <span>Automated CI/CD Gatekeeper Verdict:</span>
              </div>
              <p className={`text-xs leading-relaxed font-medium ${
                decision === 'PROCEED' ? 'text-emerald-300' : 'text-rose-300'
              }`}>
                "{prCommentReason}"
              </p>
            </div>
          </div>

        </div>

      </div>
    </div>
  );
};
