import React, { useEffect, useState } from 'react';
import { PageContainer } from '../components/layout/PageContainer';
import { Card, CardHeader, CardTitle, CardContent } from '../components/ui/Card';
import { useTelemetry } from '../context/TelemetryContext';
import { FileText, Download, Gauge } from 'lucide-react';

interface PScoreServiceEvaluation {
  serviceId: string;
  hasTelemetry: boolean;
  pScore: number;
  maturityTier: { tier: string };
  apdexAndTail?: { apdexScore: number; tailLatencyRatio: number };
  penalties: {
    driftPenaltyPts: number;
    fanOutPenaltyPts: number;
    anomalyPenaltyPts: number;
    totalPenaltyPts: number;
  };
  rawMetrics: {
    avgResponseTimeMs: number;
    p95LatencyMs: number;
    p99LatencyMs?: number;
  };
  signals: {
    driftScore: number;
    fanOutScore: number;
    directFanOutCount: number;
    anomalyScore: number;
    isAnomaly: boolean;
  };
}

interface PScoreResponse {
  evaluatedAt: number;
  evaluationLatencyMs: number;
  overallPScore: number;
  overallSScore?: number;
  overallOpScore?: number;
  maturityTier: { tier: string };
  scalabilityMaturityTier?: { tier: string };
  opRubricRollup?: {
    performancePts: number;
    scalabilityPts: number;
    totalOpPts: number;
    maxOpPts: number;
    overallOpScore: number;
  };
  clusterSubScores: {
    driftHealthScore: number;
    fanOutHealthScore: number;
    throughputHealthScore?: number;
    resourceHealthScore?: number;
    anomalyHealthScore: number;
  };
  clusterScalabilitySubScores?: {
    scalingResponsivenessHealthScore: number;
    resourceElasticityHealthScore: number;
    scalingStabilityHealthScore: number;
  };
  serviceEvaluations: PScoreServiceEvaluation[];
  recommendations: Array<{
    title: string;
    impact: string;
    description: string;
  }>;
}

const downloadPScoreDetails = (pScore: PScoreResponse | null) => {
  if (!pScore) return;
  const activeServices = pScore.serviceEvaluations.filter((service) => service.hasTelemetry);
  const anomalies = activeServices.filter((service) => service.signals.isAnomaly).length;
  const peakP99 = activeServices.reduce(
    (peak, service) => Math.max(peak, service.rawMetrics.p99LatencyMs ?? 0),
    0,
  );
  const report = [
    'PERFORMANCE & SCALABILITY SCORE DETAILS',
    'Project: Adaptive Microservice Quality & Maturity Evaluation Engine',
    'Assessment: Live 5-Component P-Score (15%) + 3-Component S-Score (20%) = 35% OP Rubric',
    `Generated: ${new Date().toISOString()}`,
    `Evaluated at: ${new Date(pScore.evaluatedAt).toISOString()}`,
    '',
    `P-Score (Performance · 15%): ${pScore.overallPScore.toFixed(1)}/100`,
    ...(pScore.overallSScore !== undefined ? [`S-Score (Scalability · 20%): ${pScore.overallSScore.toFixed(1)}/100`] : []),
    ...(pScore.overallOpScore !== undefined ? [`OP-Score (Combined · 35%): ${pScore.overallOpScore.toFixed(1)}/100`] : []),
    `Maturity tier: ${pScore.maturityTier.tier}`,
    `Points deducted (P-Score): ${(100 - pScore.overallPScore).toFixed(1)}`,
    `Evaluation latency: ${pScore.evaluationLatencyMs.toFixed(2)} ms`,
    '',
    'CLUSTER PERFORMANCE SUB-SCORES (5 COMPONENTS)',
    `- Latency Drift health (26.7%): ${pScore.clusterSubScores.driftHealthScore.toFixed(1)}/100`,
    `- Call-Tree Fan-Out health (20.0%): ${pScore.clusterSubScores.fanOutHealthScore.toFixed(1)}/100`,
    ...(pScore.clusterSubScores.throughputHealthScore !== undefined
      ? [`- Throughput Efficiency health (20.0%): ${pScore.clusterSubScores.throughputHealthScore.toFixed(1)}/100`]
      : []),
    ...(pScore.clusterSubScores.resourceHealthScore !== undefined
      ? [`- Resource Efficiency health (13.3%): ${pScore.clusterSubScores.resourceHealthScore.toFixed(1)}/100`]
      : []),
    `- ML Anomaly health (20.0%): ${pScore.clusterSubScores.anomalyHealthScore.toFixed(1)}/100`,
    ...(pScore.clusterScalabilitySubScores
      ? [
          '',
          'CLUSTER SCALABILITY SUB-SCORES (3 COMPONENTS)',
          `- Scaling Responsiveness health (35.0%): ${pScore.clusterScalabilitySubScores.scalingResponsivenessHealthScore.toFixed(1)}/100`,
          `- Resource Elasticity health (30.0%): ${pScore.clusterScalabilitySubScores.resourceElasticityHealthScore.toFixed(1)}/100`,
          `- Scaling Stability health (35.0%): ${pScore.clusterScalabilitySubScores.scalingStabilityHealthScore.toFixed(1)}/100`,
        ]
      : []),
    '',
    'LIVE SIGNALS',
    `- Active anomalies: ${anomalies}`,
    `- Peak P99 latency: ${peakP99 > 0 ? `${peakP99.toFixed(2)} ms` : 'Unavailable'}`,
    '',
    'RECOMMENDED ACTIONS',
    ...(pScore.recommendations.length > 0
      ? pScore.recommendations.map((item) => `- ${item.impact}: ${item.title} — ${item.description}`)
      : ['- No recommendations returned by the live P-Score engine.']),
  ].join('\n');
  const url = URL.createObjectURL(new Blob([report], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `p-score-details-${new Date(pScore.evaluatedAt).toISOString().slice(0, 10)}.txt`;
  link.click();
  URL.revokeObjectURL(url);
};

const downloadObservabilityDetails = (score: number, telemetry: any) => {
  const calculation = telemetry?.calculation;
  const report = [
    'OBSERVABILITY SCORE DETAILS',
    'Project: Adaptive Microservice Quality & Maturity Evaluation Engine',
    'Assessment: Live observability evaluation',
    `Generated: ${new Date().toISOString()}`,
    '',
    `O-Score: ${score.toFixed(1)}/100`,
    `Metrics source: ${telemetry?.sources.prometheus ? 'LIVE' : 'OFFLINE'}`,
    `Logs source: ${telemetry?.sources.loki ? 'LIVE' : 'OFFLINE'}`,
    `Distributed tracing source: ${telemetry?.sources.jaeger ? 'LIVE' : 'OFFLINE'}`,
    `Trace samples: ${telemetry?.traces.samples.length ?? 0}`,
    `Trace error rate: ${telemetry?.traces.errorRate == null ? 'NOT AVAILABLE' : `${telemetry.traces.errorRate.toFixed(1)}%`}`,
    '',
    'SCORE BREAKDOWN',
    `Metrics coverage: ${((calculation?.scoreBreakdown?.metricsCoverage ?? 0) * 100).toFixed(1)}%`,
    `Trace propagation: ${((calculation?.scoreBreakdown?.tracePropagation ?? 0) * 100).toFixed(1)}%`,
    `Log integrity: ${((calculation?.scoreBreakdown?.logStructuralIntegrity ?? 0) * 100).toFixed(1)}%`,
    `Blind spots: ${calculation?.blindSpotCount ?? 0}`,
  ].join('\n');
  const url = URL.createObjectURL(new Blob([report], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `observability-details-${new Date().toISOString().slice(0, 10)}.txt`;
  link.click();
  URL.revokeObjectURL(url);
};

export const Reports: React.FC = () => {
  const { telemetry, oScore } = useTelemetry();
  const [pScore, setPScore] = useState<PScoreResponse | null>(null);
  const [pScoreError, setPScoreError] = useState<string | null>(null);
  const observabilityScore = telemetry ? oScore : 0;
  const traceSourceLive = telemetry?.sources.jaeger ?? false;
  const traceCount = telemetry?.traces.samples.length ?? 0;

  useEffect(() => {
    let cancelled = false;
    const fetchPScore = async () => {
      try {
        const urls = ['/api/anomaly/pscore/evaluate', 'http://localhost:8000/pscore/evaluate'];
        for (const url of urls) {
          const response = await fetch(url);
          if (!response.ok) continue;
          const payload = await response.json();
          if (!cancelled) {
            setPScore(payload);
            setPScoreError(null);
          }
          return;
        }
        if (!cancelled) setPScoreError('P-Score engine is unavailable');
      } catch {
        if (!cancelled) setPScoreError('P-Score engine is unavailable');
      }
    };

    fetchPScore();
    const interval = window.setInterval(fetchPScore, 60_000);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, []);
  return (
    <PageContainer className="space-y-6">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Assessment Reports</h2>
          <p className="text-sm text-text-secondary mt-1">Generate and export official maturity research reports.</p>
        </div>
        <div className="flex flex-wrap justify-end gap-2">
        
        <button className="bg-text-primary text-background px-4 py-2 rounded-md text-sm font-medium flex items-center gap-2 hover:bg-text-primary/90 transition-colors">
          <Download className="w-4 h-4" /> Export PDF
        </button>
        </div>
      </div>

      <Card>
        <CardHeader className="border-b border-border/50 bg-surface-secondary/20">
          <div className="flex items-center gap-3">
            <FileText className="w-5 h-5 text-text-muted" />
            <div>
              <CardTitle className="text-lg">Executive Summary Report</CardTitle>
              <p className="text-xs text-text-muted mt-1 font-mono">Live platform evaluation</p>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-8 space-y-8 max-w-4xl mx-auto">
          <div className="text-center space-y-2">
            <h1 className="text-3xl font-semibold">Architecture Maturity Assessment</h1>
            <p className="text-text-secondary text-lg">Adaptive Microservice Quality &amp; Maturity Evaluation Engine</p>
          </div>

          <div className="grid grid-cols-2 gap-8 border-y border-border py-6">
            <div>
              <h4 className="text-sm uppercase tracking-wider text-text-muted mb-2">Overall Score</h4>
              <div className="text-5xl font-mono">{pScore ? pScore.overallPScore.toFixed(1) : '—'}</div>
              <div className="text-lg text-text-secondary mt-1">{pScore?.maturityTier.tier ?? 'P-Score unavailable'}</div>
            </div>
            <div className="space-y-2">
              <div className="flex justify-between border-b border-border/50 pb-2">
                <span className="text-text-secondary">CI/CD Maturity</span>
                <span className="font-mono">Live page</span>
              </div>
              <div className="flex justify-between border-b border-border/50 pb-2">
                <span className="text-text-secondary">Performance</span>
                <span className="font-mono">{pScore ? pScore.overallPScore.toFixed(1) : '—'}</span>
              </div>
              <div className="flex justify-between border-b border-border/50 pb-2">
                <span className="text-text-secondary">Observability</span>
                <span className="font-mono">{telemetry ? observabilityScore.toFixed(1) : '—'}</span>
              </div>
              <div className="flex justify-between pb-2">
                <span className="text-text-secondary">Fault Tolerance</span>
                <span className="font-mono">Live page</span>
              </div>
            </div>
          </div>

          <div>
            <h3 className="text-xl font-medium mb-4">Methodology</h3>
            <p className="text-text-secondary leading-relaxed text-sm">
              The architecture was evaluated against 28 distinct criteria across 4 dimensions. 
              The assessment methodology aligns with the Architecture Maturity Assessment Framework v2.1. 
              Evidence was collected through static analysis, pipeline inspection, and infrastructure-as-code review.
            </p>
          </div>

        </CardContent>
      </Card>

      <Card>
        <CardHeader className="border-b border-border/50 bg-surface-secondary/20">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <Gauge className="w-5 h-5 text-brand-obs" />
              <div>
                <CardTitle className="text-lg">Observability Assessment Report</CardTitle>
                <p className="text-xs text-text-muted mt-1 font-mono">
                  {telemetry ? `Live telemetry · ${new Date(telemetry.lastUpdated).toLocaleTimeString()}` : 'Waiting for live telemetry'}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              {telemetry && <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-400">REALTIME</span>}
              <button disabled={!telemetry || observabilityScore === null} onClick={() => observabilityScore !== null && downloadObservabilityDetails(observabilityScore, telemetry)} className="border border-brand-obs/50 text-brand-obs px-3 py-2 rounded-md text-sm font-medium flex items-center gap-2 hover:bg-brand-obs/10 transition-colors disabled:cursor-not-allowed disabled:opacity-50">
                <Download className="w-4 h-4" /> <span className="hidden sm:inline">Download Details</span>
              </button>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-8">
          <div className="grid gap-6 md:grid-cols-[1fr_1.5fr]">
            <div className="border-r-0 border-border md:border-r md:pr-8">
              <p className="text-sm uppercase tracking-wider text-text-muted">O-Score</p>
              <div className="mt-2 font-mono text-5xl text-brand-obs">{observabilityScore?.toFixed(1) ?? '—'}<span className="text-xl text-text-muted">/100</span></div>
              <p className="mt-2 text-sm text-text-secondary">Metrics, logs, and traces signal coverage</p>
            </div>
            <div className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-4">
              <div><p className="text-xs text-text-muted">Metrics coverage</p><p className="mt-1 font-mono text-xl">{telemetry ? `${((telemetry.calculation.scoreBreakdown.metricsCoverage ?? 0) * 100).toFixed(0)}%` : '—'}</p></div>
              <div><p className="text-xs text-text-muted">Log integrity</p><p className="mt-1 font-mono text-xl">{telemetry ? `${((telemetry.calculation.scoreBreakdown.logStructuralIntegrity ?? 0) * 100).toFixed(0)}%` : '—'}</p></div>
              <div><p className="text-xs text-text-muted">Distributed Tracing</p><p className="mt-1 font-mono text-xl text-indigo-400">{traceSourceLive ? `${traceCount} traces` : 'OFFLINE'}</p></div>
              <div><p className="text-xs text-text-muted">Trace Error Rate</p><p className="mt-1 font-mono text-xl">{telemetry?.traces.errorRate == null ? '—' : `${telemetry.traces.errorRate.toFixed(1)}%`}</p></div>
            </div>
          </div>
          <div className="mt-6 border-t border-border/60 pt-5">
            <h3 className="text-sm font-medium">Primary observability signals</h3>
            <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {['Logging', 'Metrics', 'Distributed Tracing', 'Root Cause Analysis'].map((item) => (
                <div key={item} className="rounded-md bg-surface-secondary/50 px-3 py-2 text-xs text-text-secondary">{item}</div>
              ))}
            </div>
          </div>
          {telemetry?.calculation.verification && (
            <div className="mt-6 rounded-md border border-emerald-500/30 bg-emerald-500/5 p-4">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium text-emerald-300">Deterministic Output Verification</h3>
                <span className="font-mono text-xs text-emerald-400">{telemetry.calculation.verification.status}</span>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                <div><span className="text-text-muted">Source coverage</span><p className="mt-1 font-mono text-text-primary">{telemetry.calculation.verification.sourceCoveragePct.toFixed(1)}%</p></div>
                <div><span className="text-text-muted">Correlation confidence</span><p className="mt-1 font-mono text-text-primary">{telemetry.calculation.verification.correlationConfidencePct.toFixed(1)}%</p></div>
                <div><span className="text-text-muted">AHP CR</span><p className="mt-1 font-mono text-text-primary">{telemetry.calculation.verification.ahpConsistencyRatio.toFixed(3)}</p></div>
                <div><span className="text-text-muted">Range checks</span><p className="mt-1 font-mono text-text-primary">{telemetry.calculation.verification.scoreRangeValid && telemetry.calculation.verification.cciRangeValid ? 'PASS' : 'REVIEW'}</p></div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="border-b border-border/50 bg-surface-secondary/20">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <Gauge className="w-5 h-5 text-brand-perf" />
              <div>
                <CardTitle className="text-lg">P-Score Performance Report</CardTitle>
                <p className="text-xs text-text-muted mt-1 font-mono">
                  {pScore ? `Live analysis · ${new Date(pScore.evaluatedAt).toLocaleTimeString()}` : pScoreError ?? 'Connecting...'}
                </p>
              </div>
            </div>
            <button disabled={!pScore} onClick={() => downloadPScoreDetails(pScore)} className="border border-brand-perf/50 text-brand-perf px-3 py-2 rounded-md text-sm font-medium flex items-center gap-2 hover:bg-brand-perf/10 transition-colors disabled:cursor-not-allowed disabled:opacity-50">
              <Download className="w-4 h-4" /> <span className="hidden sm:inline">Download Details</span>
            </button>
          </div>
        </CardHeader>
        <CardContent className="p-8">
          <div className="grid gap-6 md:grid-cols-[1fr_1.5fr]">
            <div className="border-r-0 border-border md:border-r md:pr-8">
              <p className="text-sm uppercase tracking-wider text-text-muted">Live P-Score</p>
              <div className="mt-2 font-mono text-5xl text-brand-perf">
                {pScore ? pScore.overallPScore.toFixed(1) : '—'}<span className="text-xl text-text-muted">/100</span>
              </div>
              <p className="mt-2 text-sm text-text-secondary">{pScore?.maturityTier.tier ?? 'Waiting for live telemetry'}</p>
            </div>
            <div className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-4">
              <div><p className="text-xs text-text-muted">S-Score (Scalability)</p><p className="mt-1 font-mono text-xl text-sky-400">{pScore?.overallSScore !== undefined ? `${pScore.overallSScore.toFixed(1)}/100` : '—'}</p></div>
              <div><p className="text-xs text-text-muted">OP Rollup (35%)</p><p className="mt-1 font-mono text-xl text-emerald-400">{pScore?.overallOpScore !== undefined ? `${pScore.overallOpScore.toFixed(1)}%` : '—'}</p></div>
              <div><p className="text-xs text-text-muted">Active anomalies</p><p className="mt-1 font-mono text-xl text-rose-400">{pScore ? pScore.serviceEvaluations.filter((s) => s.hasTelemetry && s.signals.isAnomaly).length : '—'}</p></div>
              <div><p className="text-xs text-text-muted">Peak P99 latency</p><p className="mt-1 font-mono text-xl text-amber-400">{pScore ? `${pScore.serviceEvaluations.reduce((peak, s) => Math.max(peak, s.rawMetrics.p99LatencyMs ?? 0), 0).toFixed(2)} ms` : '—'}</p></div>
            </div>
          </div>
          <div className="mt-6 border-t border-border/60 pt-5">
            <h3 className="text-sm font-medium">Primary score reductions</h3>
            <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {(pScore?.recommendations.length
                ? pScore.recommendations.slice(0, 4).map((item) => `${item.title} (${item.impact})`)
                : pScoreError
                  ? [pScoreError]
                  : ['Waiting for live P-Score recommendations']).map((item) => (
                    <div key={item} className="rounded-md bg-surface-secondary/50 px-3 py-2 text-xs text-text-secondary">{item}</div>
                  ))}
            </div>
          </div>
        </CardContent>
      </Card>
    </PageContainer>
  );
};
