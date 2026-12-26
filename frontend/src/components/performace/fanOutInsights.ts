import type { DAGNode, FanOutAnalysisResult } from '../../pages/FanOutAnalysisPage';

export interface ExecutionPatternInfo {
  label: string;
  shortLabel: string;
  tone: 'emerald' | 'sky' | 'amber' | 'rose';
  explanation: string;
  isInefficient: boolean;
}

export interface HopShare {
  id: string;
  serviceId: string;
  role: string;
  depth: number;
  spanDurationMs: number;
  sharePercent: number;
  isDatabase: boolean;
  isRoot: boolean;
}

export interface BottleneckDiagnosis {
  healthScore: number;
  slowestHop: HopShare | null;
  slowestDownstreamHop: HopShare | null;
  hopShares: HopShare[];
  execution: ExecutionPatternInfo;
  headline: string;
  detail: string;
}

export interface OptimizationRecommendation {
  id: string;
  priority: 'HIGH' | 'MEDIUM' | 'LOW';
  title: string;
  description: string;
  estimatedLatencySavedMs?: number;
  estimatedScoreGainPts?: number;
  category: 'parallelism' | 'caching' | 'architecture' | 'optimization' | 'resilience';
}

export type RippleScenario = 'slow_100' | 'slow_300' | 'outage';

export interface BlastRadiusImpactRow {
  serviceId: string;
  impactType: 'DIRECT' | 'CASCADED';
  viaService?: string;
  hopsAway: number;
  currentLatencyMs: number;
  projectedLatencyMs: number | null; // null = request fails in outage
  deltaMs: number | null;
  percentIncrease: number | null;
}

export interface BlastRadiusReport {
  targetNode: string;
  targetIsDatabase: boolean;
  scenario: RippleScenario;
  impactedServices: BlastRadiusImpactRow[];
  unaffectedServices: string[];
  totalClusterServices: number;
  impactPercent: number;
  severity: 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL';
  summary: string;
  mitigationHint: string;
}

export interface ClusterRiskRow {
  serviceId: string;
  healthScore: number;
  fanOutLevel: FanOutAnalysisResult['fanOutLevel'];
  criticalPathLatencyMs: number;
  directFanOutCount: number;
  maxDependencyDepth: number;
  slowestHopName: string;
  slowestHopMs: number;
  slowestHopPercent: number;
  execution: ExecutionPatternInfo;
  isApiGateway: boolean;
  hasTelemetry: boolean;
}

export function isDatabaseNode(node: { serviceId: string; role?: string }): boolean {
  const text = `${node.serviceId} ${node.role || ''}`.toLowerCase();
  return (
    text.includes('database') ||
    text.includes('persistence') ||
    text.includes('mongo') ||
    text.includes('postgres') ||
    text.includes('mysql') ||
    text.includes('mariadb') ||
    text.includes('cassandra') ||
    text.includes('redis') ||
    text.includes('cache')
  );
}

export function getExecutionPatternInfo(
  analysis: Pick<FanOutAnalysisResult, 'executionPattern' | 'sequentialRatio' | 'directFanOutCount'>
): ExecutionPatternInfo {
  const ratioPct =
    analysis.sequentialRatio !== undefined ? Math.round(analysis.sequentialRatio * 100) : null;

  if (analysis.executionPattern === 'SEQUENTIAL_N_PLUS_1') {
    return {
      label: 'One-by-One (Slow Waterfall)',
      shortLabel: 'Sequential',
      tone: 'rose',
      explanation: `Downstream calls wait for each previous call to finish${
        ratioPct !== null ? ` (${ratioPct}% sequential)` : ''
      }, stacking wait time unnecessarily.`,
      isInefficient: true,
    };
  }

  if (analysis.executionPattern === 'HYBRID_WATERFALL') {
    return {
      label: 'Mixed (Partial Waiting)',
      shortLabel: 'Hybrid',
      tone: 'amber',
      explanation: `Some downstream calls run together, but others still wait sequentially${
        ratioPct !== null ? ` (${ratioPct}% sequential)` : ''
      }.`,
      isInefficient: true,
    };
  }

  if (analysis.executionPattern === 'PARALLEL_CONCURRENT') {
    return {
      label: 'Parallel (Fast)',
      shortLabel: 'Parallel',
      tone: 'emerald',
      explanation:
        'Downstream services are called at the same time instead of waiting one-by-one, keeping wait time low.',
      isInefficient: false,
    };
  }

  if (analysis.directFanOutCount <= 1) {
    return {
      label: 'Direct Single Hop',
      shortLabel: 'Direct',
      tone: 'sky',
      explanation:
        analysis.directFanOutCount === 0
          ? 'No downstream calls required—handles requests independently.'
          : 'Calls a single downstream dependency directly with no multi-call waterfall.',
      isInefficient: false,
    };
  }

  return {
    label: 'Multi-Service Call',
    shortLabel: 'Multi-Call',
    tone: 'sky',
    explanation: `Coordinates ${analysis.directFanOutCount} downstream services to complete a request.`,
    isInefficient: false,
  };
}

export function analyzeBottleneck(analysis: FanOutAnalysisResult): BottleneckDiagnosis {
  const healthScore = Math.max(
    0,
    Math.min(100, Math.round((1 - (analysis.attenuatedFanOutScore || 0)) * 100))
  );
  const execution = getExecutionPatternInfo(analysis);
  const nodes: DAGNode[] = Array.isArray(analysis.callTreeTopology) ? analysis.callTreeTopology : [];

  const totalWorkMs = nodes.reduce((sum, n) => sum + Math.max(0, n.spanDurationMs || 0), 0);
  const denom = totalWorkMs > 0 ? totalWorkMs : Math.max(0.1, analysis.criticalPathLatencyMs || 0.1);

  const hopShares: HopShare[] = nodes
    .map((n) => {
      const dur = Math.max(0, n.spanDurationMs || 0);
      return {
        id: n.id,
        serviceId: n.serviceId,
        role: n.role,
        depth: n.depth,
        spanDurationMs: parseFloat(dur.toFixed(2)),
        sharePercent: Math.round((dur / denom) * 100),
        isDatabase: isDatabaseNode(n),
        isRoot: n.depth === 1 && n.serviceId === analysis.serviceId,
      };
    })
    .sort((a, b) => b.spanDurationMs - a.spanDurationMs);

  const slowestHop = hopShares[0] || null;
  const slowestDownstreamHop = hopShares.find((h) => !h.isRoot) || null;

  let headline = `Connection chain for ${analysis.serviceId} is healthy.`;
  let detail = execution.explanation;

  if (slowestHop) {
    if (slowestHop.isRoot && slowestDownstreamHop) {
      headline = `Most wait time happens inside ${slowestHop.serviceId} itself (${slowestHop.sharePercent}% · ${slowestHop.spanDurationMs} ms).`;
      detail = `Its slowest external dependency is ${slowestDownstreamHop.serviceId} at ${slowestDownstreamHop.spanDurationMs} ms (${slowestDownstreamHop.sharePercent}% of total work). ${execution.explanation}`;
    } else if (!slowestHop.isRoot) {
      headline = `${slowestHop.serviceId} is the #1 bottleneck, accounting for ${slowestHop.sharePercent}% (${slowestHop.spanDurationMs} ms) of the request chain.`;
      detail = `${analysis.serviceId} waits on ${slowestHop.serviceId} (${slowestHop.role}), bringing total end-to-end time to ${analysis.criticalPathLatencyMs} ms. ${execution.explanation}`;
    } else {
      headline = `${slowestHop.serviceId} handles requests directly in ${slowestHop.spanDurationMs} ms with no external bottlenecks.`;
      detail = execution.explanation;
    }
  }

  return {
    healthScore,
    slowestHop,
    slowestDownstreamHop,
    hopShares,
    execution,
    headline,
    detail,
  };
}

export function generateOptimizationRecommendations(
  analysis: FanOutAnalysisResult,
  diagnosis: BottleneckDiagnosis
): OptimizationRecommendation[] {
  const recs: OptimizationRecommendation[] = [];
  const currentDeductionPts = (analysis.attenuatedFanOutScore || 0) * 40;
  const downstreamHops = diagnosis.hopShares.filter((h) => !h.isRoot);
  const dbHops = downstreamHops.filter((h) => h.isDatabase);

  // 1. Sequential / Waterfall parallelism recommendation
  if (diagnosis.execution.isInefficient && analysis.directFanOutCount >= 2) {
    const downstreamTotal = downstreamHops.reduce((s, h) => s + h.spanDurationMs, 0);
    const maxDownstream = downstreamHops.reduce((m, h) => Math.max(m, h.spanDurationMs), 0);
    const estSavedMs = Math.max(
      2,
      parseFloat(((downstreamTotal - maxDownstream) * (analysis.sequentialRatio ?? 0.6)).toFixed(1))
    );
    const estScoreGain = parseFloat(Math.max(1.5, currentDeductionPts * 0.22).toFixed(1));

    recs.push({
      id: 'parallelize-calls',
      priority: 'HIGH',
      category: 'parallelism',
      title: 'Run independent downstream calls in parallel',
      description: `${analysis.serviceId} currently waits for downstream services one-by-one. Running independent calls concurrently (e.g., Promise.all / async fan-out) removes stacked waiting time.`,
      estimatedLatencySavedMs: estSavedMs,
      estimatedScoreGainPts: estScoreGain,
    });
  }

  // 2. Deep call-chain flattening recommendation
  if (analysis.maxDependencyDepth >= 3) {
    const excessHops = analysis.maxDependencyDepth - 2;
    const estScoreGain = parseFloat(
      Math.min(currentDeductionPts, excessHops * 0.1 * analysis.attenuationFactor * 40).toFixed(1)
    );
    const estSavedMs = parseFloat(
      Math.max(3, (analysis.criticalPathLatencyMs || 0) * 0.18).toFixed(1)
    );

    recs.push({
      id: 'flatten-chain',
      priority: analysis.maxDependencyDepth >= 4 ? 'HIGH' : 'MEDIUM',
      category: 'architecture',
      title: `Shorten the ${analysis.maxDependencyDepth}-hop request chain`,
      description: `Requests pass through ${analysis.maxDependencyDepth} layers before finishing. Combine pass-through calls or move non-urgent work to an async queue so users don't wait on every hop.`,
      estimatedLatencySavedMs: estSavedMs,
      estimatedScoreGainPts: estScoreGain > 0 ? estScoreGain : 2.0,
    });
  }

  // 3. Non-gateway high fan-out recommendation
  if (!analysis.isApiGateway && analysis.directFanOutCount >= 3) {
    const estScoreGain = parseFloat((analysis.rawFanOutPenalty * 0.7 * 40).toFixed(1));
    recs.push({
      id: 'introduce-bff',
      priority: 'HIGH',
      category: 'architecture',
      title: 'Route multi-service aggregation through an API Gateway / BFF',
      description: `${analysis.serviceId} calls ${analysis.directFanOutCount} services directly as a standard microservice. Moving fan-out aggregation to an edge gateway keeps internal services decoupled and removes heavy coupling penalties.`,
      estimatedScoreGainPts: estScoreGain,
    });
  }

  // 4. Database caching recommendation
  if (dbHops.length > 0) {
    const slowestDb = dbHops[0];
    const estSavedMs = parseFloat((slowestDb.spanDurationMs * 0.7).toFixed(1));
    recs.push({
      id: `cache-${slowestDb.serviceId}`,
      priority: slowestDb.spanDurationMs >= 20 || slowestDb.sharePercent >= 35 ? 'HIGH' : 'MEDIUM',
      category: 'caching',
      title: `Add a read cache in front of ${slowestDb.serviceId}`,
      description: `${slowestDb.serviceId} adds ${slowestDb.spanDurationMs} ms (${slowestDb.sharePercent}% of chain work) per request. Caching frequent reads in Redis or memory cuts repeated database round-trips.`,
      estimatedLatencySavedMs: estSavedMs > 0 ? estSavedMs : undefined,
    });
  }

  // 5. Internal service optimization if root dominates
  if (
    diagnosis.slowestHop?.isRoot &&
    diagnosis.slowestHop.sharePercent >= 60 &&
    diagnosis.slowestHop.spanDurationMs >= 10
  ) {
    const estSavedMs = parseFloat((diagnosis.slowestHop.spanDurationMs * 0.3).toFixed(1));
    recs.push({
      id: 'optimize-self',
      priority: diagnosis.slowestHop.spanDurationMs >= 40 ? 'HIGH' : 'MEDIUM',
      category: 'optimization',
      title: `Profile internal work inside ${analysis.serviceId}`,
      description: `${diagnosis.slowestHop.sharePercent}% of request time (${diagnosis.slowestHop.spanDurationMs} ms) happens inside ${analysis.serviceId} itself rather than downstream calls. Optimizing serialization, loops, or payload size will yield the fastest speedup.`,
      estimatedLatencySavedMs: estSavedMs,
    });
  }

  // 6. Always include a constructive resilience/safeguard recommendation if healthy
  if (recs.length < 2) {
    const depsText =
      analysis.downstreamServices.length > 0
        ? analysis.downstreamServices.slice(0, 3).join(', ')
        : 'downstream services';
    recs.push({
      id: 'timeouts-circuit-breakers',
      priority: 'LOW',
      category: 'resilience',
      title: 'Protect this chain with strict timeouts & circuit breakers',
      description: `Your connection structure is in good shape. Keep explicit request timeouts and circuit breakers on ${depsText} so a sudden slowdown in one dependency cannot stall end users.`,
    });
  }

  const priorityOrder = { HIGH: 0, MEDIUM: 1, LOW: 2 };
  return recs.sort((a, b) => priorityOrder[a.priority] - priorityOrder[b.priority]).slice(0, 4);
}

/**
 * Computes every unique service/database across the cluster that can be tested in the
 * Failure Ripple / Blast Radius checker.
 */
export function collectClusterTargetNodes(allServices: FanOutAnalysisResult[]): {
  id: string;
  isDatabase: boolean;
}[] {
  const map = new Map<string, boolean>();
  for (const svc of allServices) {
    if (!map.has(svc.serviceId)) {
      map.set(svc.serviceId, isDatabaseNode({ serviceId: svc.serviceId }));
    }
    for (const d of svc.downstreamServices || []) {
      if (!map.has(d)) {
        map.set(d, isDatabaseNode({ serviceId: d }));
      }
    }
    for (const node of svc.callTreeTopology || []) {
      const isDb = isDatabaseNode(node);
      map.set(node.serviceId, map.get(node.serviceId) || isDb);
    }
  }
  return Array.from(map.entries()).map(([id, isDatabase]) => ({ id, isDatabase }));
}

/**
 * Walks the cluster dependency graph backwards from `targetNode` to determine
 * both direct callers and cascaded (transitive) upstream services impacted by
 * a slowdown or outage in `targetNode`.
 */
export function computeBlastRadius(
  allServices: FanOutAnalysisResult[],
  targetNode: string,
  scenario: RippleScenario
): BlastRadiusReport {
  const validServices = allServices.filter((s) => s.hasTelemetry !== false && s.fanOutLevel !== 'NO_DATA');
  const serviceMap = new Map<string, FanOutAnalysisResult>();
  for (const s of validServices) {
    serviceMap.set(s.serviceId, s);
  }

  // Build reverse adjacency map: dependency -> set of direct callers
  const reverseDeps = new Map<string, Set<string>>();
  const addEdge = (caller: string, callee: string) => {
    if (!caller || !callee || caller === callee) return;
    if (!reverseDeps.has(callee)) reverseDeps.set(callee, new Set());
    reverseDeps.get(callee)!.add(caller);
  };

  for (const svc of validServices) {
    for (const dep of svc.downstreamServices || []) {
      addEdge(svc.serviceId, dep);
    }
    for (const node of svc.callTreeTopology || []) {
      if (node.parentServiceId) {
        addEdge(node.parentServiceId, node.serviceId);
      }
      for (const child of node.childrenServiceIds || []) {
        addEdge(node.serviceId, child);
      }
    }
  }

  // BFS backwards from targetNode
  const visited = new Map<string, { hops: number; via: string }>();
  const queue: { node: string; hops: number; via: string }[] = [{ node: targetNode, hops: 0, via: targetNode }];
  visited.set(targetNode, { hops: 0, via: targetNode });

  while (queue.length > 0) {
    const curr = queue.shift()!;
    const callers = reverseDeps.get(curr.node);
    if (!callers) continue;
    for (const caller of callers) {
      if (!visited.has(caller)) {
        visited.set(caller, { hops: curr.hops + 1, via: curr.node });
        queue.push({ node: caller, hops: curr.hops + 1, via: curr.node });
      }
    }
  }

  const delayMs = scenario === 'slow_100' ? 100 : scenario === 'slow_300' ? 300 : null;
  const impactedServices: BlastRadiusImpactRow[] = [];
  const unaffectedServices: string[] = [];

  for (const svc of validServices) {
    if (svc.serviceId === targetNode) {
      // Target itself is impacted if it's a monitored top-level service
      const cur = svc.criticalPathLatencyMs || svc.rootSpanLatencyMs || 0;
      const proj = delayMs === null ? null : parseFloat((cur + delayMs).toFixed(1));
      impactedServices.push({
        serviceId: svc.serviceId,
        impactType: 'DIRECT',
        hopsAway: 0,
        currentLatencyMs: parseFloat(cur.toFixed(1)),
        projectedLatencyMs: proj,
        deltaMs: delayMs,
        percentIncrease: delayMs !== null && cur > 0 ? Math.round((delayMs / cur) * 100) : null,
      });
      continue;
    }

    const hit = visited.get(svc.serviceId);
    if (hit) {
      const cur = svc.criticalPathLatencyMs || svc.rootSpanLatencyMs || 0;
      const proj = delayMs === null ? null : parseFloat((cur + delayMs).toFixed(1));
      impactedServices.push({
        serviceId: svc.serviceId,
        impactType: hit.hops === 1 ? 'DIRECT' : 'CASCADED',
        viaService: hit.hops > 1 ? hit.via : undefined,
        hopsAway: hit.hops,
        currentLatencyMs: parseFloat(cur.toFixed(1)),
        projectedLatencyMs: proj,
        deltaMs: delayMs,
        percentIncrease: delayMs !== null && cur > 0 ? Math.round((delayMs / cur) * 100) : null,
      });
    } else {
      unaffectedServices.push(svc.serviceId);
    }
  }

  impactedServices.sort((a, b) => a.hopsAway - b.hopsAway);

  const totalClusterServices = Math.max(1, validServices.length);
  const impactPercent = Math.round((impactedServices.length / totalClusterServices) * 100);
  const targetIsDatabase = isDatabaseNode({ serviceId: targetNode });

  let severity: BlastRadiusReport['severity'] = 'LOW';
  if (scenario === 'outage' && impactPercent >= 50) severity = 'CRITICAL';
  else if (impactPercent >= 75 || (scenario === 'outage' && impactedServices.length >= 2)) severity = 'HIGH';
  else if (impactPercent >= 40 || impactedServices.length >= 2) severity = 'MODERATE';

  const scenarioLabel =
    scenario === 'outage'
      ? 'goes offline'
      : scenario === 'slow_300'
      ? 'slows down by +300 ms'
      : 'slows down by +100 ms';

  const summary =
    impactedServices.length === 0
      ? `If ${targetNode} ${scenarioLabel}, no other monitored services are affected (well isolated).`
      : `If ${targetNode} ${scenarioLabel}, ${impactedServices.length} of ${totalClusterServices} monitored services (${impactPercent}%) are affected${
          impactedServices.some((i) => i.impactType === 'CASCADED')
            ? ', including cascaded upstream impact.'
            : '.'
        }`;

  const mitigationHint = targetIsDatabase
    ? `Add a read cache or fallback response in callers of ${targetNode} so database slowdowns don't ripple up to end users.`
    : `Place a short timeout and circuit breaker on calls to ${targetNode} to contain latency spikes before they cascade upstream.`;

  return {
    targetNode,
    targetIsDatabase,
    scenario,
    impactedServices,
    unaffectedServices,
    totalClusterServices,
    impactPercent,
    severity,
    summary,
    mitigationHint,
  };
}

export function buildClusterRiskTable(allServices: FanOutAnalysisResult[]): ClusterRiskRow[] {
  return allServices
    .map((svc) => {
      const diag = analyzeBottleneck(svc);
      return {
        serviceId: svc.serviceId,
        healthScore: diag.healthScore,
        fanOutLevel: svc.fanOutLevel,
        criticalPathLatencyMs: parseFloat((svc.criticalPathLatencyMs || 0).toFixed(1)),
        directFanOutCount: svc.directFanOutCount,
        maxDependencyDepth: svc.maxDependencyDepth,
        slowestHopName: diag.slowestHop?.serviceId || svc.serviceId,
        slowestHopMs: diag.slowestHop?.spanDurationMs ?? 0,
        slowestHopPercent: diag.slowestHop?.sharePercent ?? 100,
        execution: diag.execution,
        isApiGateway: svc.isApiGateway,
        hasTelemetry: svc.hasTelemetry !== false && svc.fanOutLevel !== 'NO_DATA',
      };
    })
    .sort((a, b) => {
      // Services with telemetry first, then lowest health score (highest risk) first, then highest latency
      if (a.hasTelemetry !== b.hasTelemetry) return a.hasTelemetry ? -1 : 1;
      if (a.healthScore !== b.healthScore) return a.healthScore - b.healthScore;
      return b.criticalPathLatencyMs - a.criticalPathLatencyMs;
    });
}
