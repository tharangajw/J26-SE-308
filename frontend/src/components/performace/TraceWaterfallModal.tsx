import React, { useEffect, useMemo, useState } from 'react';
import {
  X,
  GitBranch,
  Zap,
  Flame,
  RefreshCw,
  AlertTriangle,
  CheckCircle2
} from 'lucide-react';

/**
 * Interactive distributed-trace waterfall modal backed by live Telemetry Collector
 * (/api/telemetry/phase3 fanOutTopologyAnalysis: Jaeger traces -> Docker live DAG -> Prometheus).
 */
export interface TraceSpanItem {
  id: string;
  serviceId: string;
  operationName: string;
  depth: number;
  durationMs: number;
  offsetMs: number;
  isBottleneck?: boolean;
  status: 'OK' | 'ERROR' | 'DEGRADED';
  componentType: 'GATEWAY' | 'SERVICE' | 'DATABASE' | 'CACHE';
}

interface RawDAGNode {
  id: string;
  serviceId: string;
  role: string;
  parentServiceId: string | null;
  childrenServiceIds: string[];
  depth: number;
  spanDurationMs: number;
  isApiGateway: boolean;
}

interface RawFanOutResult {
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
  rootSpanLatencyMs?: number;
  criticalPathLatencyMs: number;
  amplificationMultiplier: number;
  callTreeTopology: RawDAGNode[];
  summary?: string;
}

interface TraceWaterfallModalProps {
  isOpen: boolean;
  onClose: () => void;
  serviceId: string;
  totalDurationMs?: number;
  isApiGateway?: boolean;
  executionPattern?: string;
}

function inferComponentType(node: RawDAGNode): TraceSpanItem['componentType'] {
  const text = `${node.role} ${node.serviceId}`.toLowerCase();
  if (node.isApiGateway || text.includes('gateway') || text.includes('ingress')) return 'GATEWAY';
  if (
    text.includes('database') ||
    text.includes('persistence') ||
    text.includes('mongo') ||
    text.includes('postgres') ||
    text.includes('mysql') ||
    text.includes('sql')
  ) {
    return 'DATABASE';
  }
  if (text.includes('cache') || text.includes('redis') || text.includes('memcached')) return 'CACHE';
  return 'SERVICE';
}

function formatExecutionMode(pattern?: string): string {
  switch (pattern) {
    case 'SEQUENTIAL_N_PLUS_1':
      return 'Sequential N+1 (Blocking)';
    case 'HYBRID_WATERFALL':
      return 'Hybrid Waterfall';
    case 'PARALLEL_CONCURRENT':
      return 'Parallel Concurrent';
    default:
      return 'Single-Hop Execution';
  }
}

function formatSourceLabel(source?: RawFanOutResult['telemetrySource'], traceId?: string): string {
  if (source === 'JAEGER_TRACE') {
    return `Jaeger Live Distributed Trace${traceId ? ` (Trace ID: ${traceId.slice(0, 12)})` : ''}`;
  }
  if (source === 'DOCKER_LIVE_TOPOLOGY') {
    return 'Docker Engine Live Container Dependency DAG + Measured Latency';
  }
  if (source === 'PROMETHEUS_LIVE') {
    return 'Prometheus Live Response Latency (:9090)';
  }
  return 'No Active Trace Telemetry';
}

export const TraceWaterfallModal: React.FC<TraceWaterfallModalProps> = ({
  isOpen,
  onClose,
  serviceId,
  totalDurationMs,
  isApiGateway = false,
  executionPattern
}) => {
  const [topology, setTopology] = useState<RawFanOutResult | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen || !serviceId) return;
    let cancelled = false;

    async function loadLiveTopology() {
      setIsLoading(true);
      setErrorMsg(null);
      try {
        const qs = `?services=${encodeURIComponent(serviceId)}`;
        let res: Response;
        try {
          res = await fetch(`/api/telemetry/phase3${qs}`);
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
        } catch {
          res = await fetch(`http://localhost:8787/api/telemetry/phase3${qs}`);
        }

        if (!res.ok) {
          throw new Error(`Telemetry Collector returned HTTP ${res.status}`);
        }

        const json = await res.json();
        const list: RawFanOutResult[] = Array.isArray(json?.fanOutTopologyAnalysis)
          ? json.fanOutTopologyAnalysis
          : [];
        const matched =
          list.find((item) => item.serviceId === serviceId) || list[0] || null;

        if (!cancelled) {
          setTopology(matched);
        }
      } catch (err: any) {
        if (!cancelled) {
          setTopology(null);
          setErrorMsg(
            err?.message || 'Unable to fetch live trace topology from Telemetry Collector (:8787).'
          );
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    }

    loadLiveTopology();
    return () => {
      cancelled = true;
    };
  }, [isOpen, serviceId]);

  const effectiveIsGateway = topology?.isApiGateway ?? isApiGateway;
  const effectivePattern = topology?.executionPattern ?? executionPattern ?? 'SINGLE';
  const effectiveSeqRatio =
    typeof topology?.sequentialRatio === 'number'
      ? topology.sequentialRatio
      : effectivePattern === 'SEQUENTIAL_N_PLUS_1'
      ? 0.85
      : effectivePattern === 'HYBRID_WATERFALL'
      ? 0.5
      : 0.15;

  const { spans, timelineTotalMs, criticalSpan } = useMemo(() => {
    const rawNodes = topology?.callTreeTopology || [];
    if (!topology?.hasTelemetry || rawNodes.length === 0) {
      return { spans: [] as TraceSpanItem[], timelineTotalMs: 0, criticalSpan: null as TraceSpanItem | null };
    }

    const sorted = [...rawNodes].sort((a, b) => a.depth - b.depth || b.spanDurationMs - a.spanDurationMs);
    const depthStartOffset = new Map<number, number>();
    const depthCursor = new Map<number, number>();
    depthStartOffset.set(1, 0);

    const byDepth = new Map<number, RawDAGNode[]>();
    for (const node of sorted) {
      const group = byDepth.get(node.depth) || [];
      group.push(node);
      byDepth.set(node.depth, group);
    }

    const depths = Array.from(byDepth.keys()).sort((a, b) => a - b);
    for (let i = 1; i < depths.length; i++) {
      const prevDepth = depths[i - 1];
      const currDepth = depths[i];
      const prevNodes = byDepth.get(prevDepth) || [];
      const prevStart = depthStartOffset.get(prevDepth) || 0;
      const prevMaxDur = prevNodes.reduce((m, n) => Math.max(m, n.spanDurationMs || 0), 0);
      depthStartOffset.set(currDepth, prevStart + Math.max(0.5, prevMaxDur * 0.12));
    }

    // Identify bottleneck: slowest downstream hop if present, otherwise slowest node
    const downstreamNodes = sorted.filter((n) => n.depth > 1);
    const bottleneckPool = downstreamNodes.length > 0 ? downstreamNodes : sorted;
    const slowestNode = bottleneckPool.reduce(
      (maxNode, n) => (n.spanDurationMs > maxNode.spanDurationMs ? n : maxNode),
      bottleneckPool[0]
    );

    const built: TraceSpanItem[] = [];
    for (const node of sorted) {
      const dur = Math.max(0.5, Number(node.spanDurationMs || 0));
      const baseOffset = depthStartOffset.get(node.depth) || 0;
      const existingCursor = depthCursor.get(node.depth);
      const offsetMs =
        node.depth === 1
          ? 0
          : existingCursor === undefined
          ? baseOffset
          : existingCursor;

      // Advance sibling cursor according to observed sequentialRatio (0 = parallel, 1 = sequential)
      if (node.depth > 1) {
        const nextOffset = offsetMs + dur * effectiveSeqRatio;
        depthCursor.set(node.depth, nextOffset);
      }

      const compType = inferComponentType(node);
      const isBottleneck = Boolean(slowestNode && node.id === slowestNode.id && dur > 0);
      built.push({
        id: node.id,
        serviceId: node.serviceId,
        operationName: `${node.role} (Depth ${node.depth})`,
        depth: node.depth,
        durationMs: parseFloat(dur.toFixed(2)),
        offsetMs: parseFloat(offsetMs.toFixed(2)),
        isBottleneck,
        status: isBottleneck && dur >= 50 ? 'DEGRADED' : 'OK',
        componentType: compType
      });
    }

    const maxSpanEnd = built.reduce((m, s) => Math.max(m, s.offsetMs + s.durationMs), 0);
    const totalMs = Math.max(
      1,
      Number(topology.criticalPathLatencyMs || 0),
      Number(totalDurationMs || 0),
      maxSpanEnd
    );

    const crit = built.find((s) => s.isBottleneck) || built[built.length - 1] || null;
    return {
      spans: built,
      timelineTotalMs: parseFloat(totalMs.toFixed(2)),
      criticalSpan: crit
    };
  }, [topology, totalDurationMs, effectiveSeqRatio]);

  if (!isOpen) return null;

  const bottleneckPct =
    criticalSpan && timelineTotalMs > 0
      ? Math.min(100, Math.round((criticalSpan.durationMs / timelineTotalMs) * 100))
      : 0;

  const remediationText = (() => {
    if (!criticalSpan) {
      return 'Ensure Jaeger OTLP tracing or Docker container metrics are active to inspect live call-tree spans.';
    }
    if (criticalSpan.componentType === 'DATABASE') {
      return `Add compound indexes on queried fields and introduce Redis read-through caching in front of ${criticalSpan.serviceId} to cut downstream persistence latency.`;
    }
    if (effectivePattern === 'SEQUENTIAL_N_PLUS_1') {
      return `Parallelize independent downstream calls using Promise.all() / async fan-out to remove serial blocking on ${criticalSpan.serviceId}.`;
    }
    if (spans.length <= 1) {
      return `Service ${serviceId} operates as a single-hop node with no downstream call-tree amplification detected.`;
    }
    return `Profile slow handlers on ${criticalSpan.serviceId} and apply HTTP keep-alive connection pooling or response caching to trim critical-path latency.`;
  })();

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[#05070B]/80 p-4 sm:p-6 backdrop-blur-md animate-in fade-in duration-200">
      <div className="relative flex max-h-[90vh] w-full max-w-4xl flex-col rounded-[28px] border border-white/[0.1] bg-[#101520] shadow-[0_32px_90px_-20px_rgba(0,0,0,0.85)] overflow-hidden">
        {/* Modal Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] bg-[#141A27]/80 px-7 py-5">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-sky-500/15 text-sky-400 border border-sky-500/30">
              <GitBranch className="h-5 w-5" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[10px] font-mono uppercase font-bold tracking-wider text-sky-400">
                  Live Call-Tree &amp; Trace Timeline
                </span>
                <span className="rounded bg-surface px-2 py-0.5 font-mono text-[10px] font-bold text-text-primary border border-border">
                  {serviceId}
                </span>
                {effectiveIsGateway && (
                  <span className="rounded bg-sky-500/15 border border-sky-500/30 px-1.5 py-0.5 font-mono text-[10px] text-sky-400">
                    Gateway (0.3x Attenuation)
                  </span>
                )}
              </div>
              <h3 className="text-base font-bold text-text-primary mt-0.5">
                Critical Path Latency &amp; Dependency Execution Waterfall
              </h3>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border bg-surface p-1.5 text-text-muted hover:text-text-primary hover:bg-surface-secondary transition-colors"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Modal Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {isLoading ? (
            <div className="flex flex-col items-center justify-center py-16 space-y-3 text-center">
              <RefreshCw className="h-7 w-7 animate-spin text-sky-400" />
              <p className="text-sm font-medium text-zinc-200">
                Fetching live call-tree spans for {serviceId}...
              </p>
              <p className="text-xs text-zinc-400 font-mono">
                Querying Jaeger (:16686) and Docker Engine live topology via Telemetry Collector (:8787)
              </p>
            </div>
          ) : errorMsg || spans.length === 0 ? (
            <div className="rounded-2xl border border-amber-500/30 bg-amber-500/[0.06] p-8 text-center space-y-3">
              <AlertTriangle className="h-8 w-8 text-amber-400 mx-auto" />
              <h4 className="text-sm font-bold text-zinc-100">
                No Live Trace or Dependency Topology Available for &ldquo;{serviceId}&rdquo;
              </h4>
              <p className="text-xs text-zinc-400 max-w-lg mx-auto leading-relaxed">
                {errorMsg ||
                  topology?.summary ||
                  'No active Jaeger distributed traces or running Docker container dependencies were detected for this service.'}
              </p>
            </div>
          ) : (
            <>
              {/* Critical Path Callout Banner */}
              {criticalSpan && (
                <div
                  className={`rounded-xl border p-4 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 ${
                    effectivePattern === 'SEQUENTIAL_N_PLUS_1' || criticalSpan.durationMs >= 50
                      ? 'border-rose-500/40 bg-rose-500/10'
                      : 'border-emerald-500/35 bg-emerald-500/10'
                  }`}
                >
                  <div className="flex items-start gap-3">
                    {effectivePattern === 'SEQUENTIAL_N_PLUS_1' || criticalSpan.durationMs >= 50 ? (
                      <Flame className="h-5 w-5 text-rose-400 shrink-0 mt-0.5" />
                    ) : (
                      <CheckCircle2 className="h-5 w-5 text-emerald-400 shrink-0 mt-0.5" />
                    )}
                    <div className="space-y-0.5">
                      <div
                        className={`text-xs font-bold font-mono uppercase flex items-center gap-1.5 ${
                          effectivePattern === 'SEQUENTIAL_N_PLUS_1' || criticalSpan.durationMs >= 50
                            ? 'text-rose-400'
                            : 'text-emerald-400'
                        }`}
                      >
                        Slowest Span: {criticalSpan.serviceId} ({bottleneckPct}% of critical path)
                      </div>
                      <p className="text-xs text-text-secondary leading-relaxed">
                        Node <code className="font-mono text-text-primary">{criticalSpan.operationName}</code> measured{' '}
                        <strong className="font-mono text-text-primary">{criticalSpan.durationMs.toFixed(1)} ms</strong> across a{' '}
                        <strong className="font-mono text-text-primary">{timelineTotalMs.toFixed(1)} ms</strong> critical path
                        ({topology?.directFanOutCount ?? 0} direct calls · depth {topology?.maxDependencyDepth ?? 1}).
                      </p>
                    </div>
                  </div>

                  <div className="rounded-lg border border-white/[0.1] bg-surface px-3 py-1.5 font-mono text-xs text-right shrink-0">
                    <div className="text-[10px] uppercase text-text-muted">Execution Mode</div>
                    <div
                      className={`font-bold ${
                        effectivePattern === 'SEQUENTIAL_N_PLUS_1' ? 'text-rose-400' : 'text-sky-300'
                      }`}
                    >
                      {formatExecutionMode(effectivePattern)}
                    </div>
                  </div>
                </div>
              )}

              {/* Waterfall Timing Chart */}
              <div className="space-y-3">
                <div className="flex items-center justify-between text-xs font-mono text-text-muted border-b border-border/60 pb-2">
                  <span>Discovered Service / Hop Span ({spans.length})</span>
                  <div className="flex items-center gap-6">
                    <span>0 ms</span>
                    <span>{(timelineTotalMs * 0.5).toFixed(1)} ms</span>
                    <span>{timelineTotalMs.toFixed(1)} ms</span>
                  </div>
                </div>

                <div className="space-y-2.5">
                  {spans.map((span, idx) => {
                    const widthPct = Math.min(100, Math.max(4, (span.durationMs / timelineTotalMs) * 100));
                    const offsetPct = Math.min(96 - widthPct, Math.max(0, (span.offsetMs / timelineTotalMs) * 100));

                    const getBarColor = () => {
                      if (span.isBottleneck && spans.length > 1) {
                        return 'bg-rose-500 border border-rose-400 shadow-sm shadow-rose-500/30';
                      }
                      if (span.componentType === 'GATEWAY') return 'bg-sky-400/80 border border-sky-300';
                      if (span.componentType === 'DATABASE') return 'bg-amber-400/80 border border-amber-300';
                      if (span.componentType === 'CACHE') return 'bg-emerald-400/80 border border-emerald-300';
                      return 'bg-brand-perf/80 border border-brand-perf/60';
                    };

                    return (
                      <div
                        key={`${span.id}-${idx}`}
                        className="rounded-lg border border-border/70 bg-surface-secondary/20 p-3 space-y-2 hover:bg-surface-secondary/40 transition-colors"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-xs font-bold text-text-primary">
                              {idx + 1}. {span.serviceId}
                            </span>
                            <span className="font-mono text-[11px] text-text-muted truncate max-w-[280px]">
                              {span.operationName}
                            </span>
                            {span.isBottleneck && spans.length > 1 && (
                              <span className="rounded bg-rose-500/20 border border-rose-500/40 px-1.5 py-0.2 font-mono text-[10px] font-bold text-rose-400">
                                Slowest Hop
                              </span>
                            )}
                          </div>

                          <span className="font-mono font-bold text-text-primary">
                            {span.durationMs.toFixed(1)} ms{' '}
                            <span className="text-[10px] text-text-muted">
                              ({Math.min(100, Math.round((span.durationMs / timelineTotalMs) * 100))}%)
                            </span>
                          </span>
                        </div>

                        {/* Timeline Bar */}
                        <div className="relative h-3 w-full rounded-full bg-surface-secondary/60 overflow-hidden">
                          <div
                            className={`absolute h-full rounded-full transition-all duration-500 ${getBarColor()}`}
                            style={{
                              left: `${offsetPct}%`,
                              width: `${widthPct}%`
                            }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Architectural Recommendation Callout */}
              <div className="rounded-xl border border-sky-500/30 bg-sky-500/5 p-4 flex items-center justify-between gap-4">
                <div className="space-y-0.5">
                  <div className="text-xs font-bold font-mono uppercase text-sky-400 flex items-center gap-1.5">
                    <Zap className="h-4 w-4" /> Remediation Insight
                  </div>
                  <p className="text-xs text-text-secondary leading-relaxed">{remediationText}</p>
                </div>
              </div>
            </>
          )}
        </div>

        {/* Modal Footer */}
        <div className="flex items-center justify-between border-t border-white/[0.08] bg-[#141A27]/70 px-7 py-5">
          <span className="text-xs font-mono text-text-muted">
            Source: {formatSourceLabel(topology?.telemetrySource, topology?.traceId)}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border bg-surface px-4 py-2 text-xs font-medium text-text-secondary hover:text-text-primary transition-colors"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
};
