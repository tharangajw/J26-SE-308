import React, { useEffect, useState } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import {
  Printer,
  ArrowLeft,
  FileText,
  CheckCircle2,
  Maximize2,
  Activity,
  Database,
  GitBranch,
  ShieldCheck,
  Server,
  AlertTriangle
} from 'lucide-react';
import { ReportService } from '../services/reportService';
import type { PScoreExecutiveReport, MetricThreshold } from '../services/reportService';

/**
 * Standalone printable Engineering Technical Report (/reports/technical)
 * detailing 5-Component P-Score (15%), 3-Component S-Score (20%), SLI/SLO/SLA compliance,
 * Apdex v1.1, Scalability telemetry, and live recommendations.
 */
function complianceBadge(status: MetricThreshold['status']) {
  if (status === 'COMPLIANT') {
    return { cls: 'bg-emerald-100 text-emerald-800', label: 'COMPLIANT' };
  }
  if (status === 'AT_RISK') {
    return { cls: 'bg-amber-100 text-amber-800', label: 'AT RISK' };
  }
  return { cls: 'bg-rose-100 text-rose-800', label: 'BREACHED' };
}

export const PScoreTechnicalReportPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const serviceId = searchParams.get('service') || '';
  const autoPrint = searchParams.get('autoPrint') === 'true';

  const [report, setReport] = useState<PScoreExecutiveReport | null>(null);
  const [history, setHistory] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function loadData() {
      setLoading(true);
      try {
        let evalData: any = null;
        const qs = serviceId ? `?services=${encodeURIComponent(serviceId)}` : '';
        try {
          const res = await fetch(`/api/anomaly/pscore/evaluate${qs}`);
          if (res.ok) evalData = await res.json();
        } catch {}

        const resolvedTarget =
          serviceId || evalData?.serviceEvaluations?.[0]?.serviceId || 'cluster-wide';
        const built = ReportService.buildExecutiveReport(evalData || {}, resolvedTarget);
        setReport(built);

        const hist = await ReportService.getHistory(resolvedTarget);
        setHistory(hist);
      } catch (err) {
        console.error('Failed to load technical report:', err);
      } finally {
        setLoading(false);
      }
    }

    loadData();
  }, [serviceId]);

  useEffect(() => {
    if (!loading && report && autoPrint) {
      const timer = setTimeout(() => {
        window.print();
      }, 500);
      return () => clearTimeout(timer);
    }
  }, [loading, report, autoPrint]);

  if (loading || !report) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-100 font-sans text-slate-700">
        <div className="flex flex-col items-center gap-3">
          <div className="h-8 w-8 animate-spin rounded-full border-4 border-slate-900 border-t-transparent" />
          <p className="text-sm font-medium">Generating Comprehensive Technical Audit (4 Pages)...</p>
        </div>
      </div>
    );
  }

  const availBadge = complianceBadge(report.sliSloSla.availability.status);
  const p95Badge = complianceBadge(report.sliSloSla.p95Latency.status);
  const p99Badge = complianceBadge(report.sliSloSla.p99Latency.status);
  const errBadge = complianceBadge(report.sliSloSla.errorRate.status);
  const apdexStatus: MetricThreshold['status'] =
    report.redMetrics.apdexScore >= 0.85
      ? 'COMPLIANT'
      : report.redMetrics.apdexScore >= 0.7
      ? 'AT_RISK'
      : 'BREACHED';
  const apdexBadge = complianceBadge(apdexStatus);

  const releaseRec = report.sliSloSla.errorBudget.releaseRecommendation;
  const isApproved = releaseRec === 'SAFE_TO_DEPLOY';
  const isCanary = releaseRec === 'PROCEED_WITH_CANARY';

  const perfRows = [
    {
      label: 'P1. Historical Latency Drift (4% OP)',
      weightPct: (report.weights.drift * 100).toFixed(1),
      penalty: report.signals.driftScore,
      deducted: report.penalties.driftPenaltyPts,
    },
    {
      label: 'P2. Call-Tree Fan-Out (3% OP)',
      weightPct: (report.weights.fanout * 100).toFixed(1),
      penalty: report.signals.fanOutScore,
      deducted: report.penalties.fanOutPenaltyPts,
    },
    {
      label: 'P3. Throughput Efficiency (3% OP)',
      weightPct: (report.weights.throughput * 100).toFixed(1),
      penalty: report.signals.throughputScore,
      deducted: report.penalties.throughputPenaltyPts,
    },
    {
      label: 'P4. Resource Efficiency (2% OP)',
      weightPct: (report.weights.resource * 100).toFixed(1),
      penalty: report.signals.resourceScore,
      deducted: report.penalties.resourcePenaltyPts,
    },
    {
      label: 'P5. Isolation Forest ML Anomaly (3% OP)',
      weightPct: (report.weights.anomaly * 100).toFixed(1),
      penalty: report.signals.anomalyScore,
      deducted: report.penalties.anomalyPenaltyPts,
    },
  ];

  const scaleRows = [
    {
      label: 'S1. Scaling Responsiveness (7% OP)',
      weightPct: (report.scalability.weights.scalingResponsiveness * 100).toFixed(1),
      penalty: report.scalability.signals.responsivenessScore,
      level: report.scalability.signals.responsivenessLevel,
      deducted: report.scalability.penalties.responsivenessPenaltyPts,
    },
    {
      label: 'S2. Resource Elasticity (6% OP)',
      weightPct: (report.scalability.weights.resourceElasticity * 100).toFixed(1),
      penalty: report.scalability.signals.elasticityScore,
      level: report.scalability.signals.elasticityLevel,
      deducted: report.scalability.penalties.elasticityPenaltyPts,
    },
    {
      label: 'S3. Scaling Stability (7% OP)',
      weightPct: (report.scalability.weights.scalingStability * 100).toFixed(1),
      penalty: report.scalability.signals.stabilityScore,
      level: report.scalability.signals.stabilityLevel,
      deducted: report.scalability.penalties.stabilityPenaltyPts,
    },
  ];

  return (
    <div className="min-h-screen bg-slate-200/70 p-4 sm:p-8 font-sans antialiased text-slate-900 flex flex-col items-center">
      <style>{`
        @page {
          size: A4 portrait;
          margin: 12mm 10mm;
        }
        @media print {
          html, body {
            background: #ffffff !important;
            margin: 0 !important;
            padding: 0 !important;
          }
          .no-print {
            display: none !important;
          }
          .a4-page {
            box-shadow: none !important;
            border: none !important;
            padding: 0 !important;
            margin: 0 !important;
            width: 100% !important;
            max-width: 100% !important;
            min-height: auto !important;
            page-break-after: always;
            break-after: page;
          }
        }
      `}</style>

      {/* Floating Control Bar */}
      <div className="no-print mb-4 flex w-full max-w-[794px] items-center justify-between rounded-lg bg-slate-900 px-4 py-2.5 text-white shadow-md">
        <Link
          to="/dimensions/performance"
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-300 hover:text-white transition-colors"
        >
          <ArrowLeft className="h-4 w-4" /> Back to Dashboard
        </Link>
        <div className="flex items-center gap-3">
          <Link
            to={`/reports/summary?service=${encodeURIComponent(report.serviceId)}`}
            className="inline-flex items-center gap-1.5 text-xs text-emerald-400 hover:text-emerald-300 font-medium underline"
          >
            <FileText className="h-3.5 w-3.5" /> View 1-Page Summary Report
          </Link>
          <button
            type="button"
            onClick={() => window.print()}
            className="inline-flex items-center gap-1.5 rounded bg-amber-400 px-3.5 py-1.5 text-xs font-bold text-slate-950 shadow hover:bg-amber-300 transition-all"
          >
            <Printer className="h-3.5 w-3.5" /> Print Technical PDF (4 Pages)
          </button>
        </div>
      </div>

      <div className="flex flex-col gap-8 w-full max-w-[794px]">
        {/* PAGE 1: 5-COMPONENT P-SCORE & COMBINED 35% OP SYNTHESIS */}
        <div className="a4-page w-full bg-white p-8 rounded-lg shadow-xl border border-slate-300 flex flex-col justify-between min-h-[1050px]">
          <div className="space-y-6">
            <div className="border-b-2 border-slate-900 pb-4 flex items-start justify-between">
              <div>
                <span className="text-[11px] font-mono font-bold tracking-widest text-slate-500 uppercase">
                  SLIIT RESEARCH PROJECT J26-SE-308 · OPERATIONAL PERFORMANCE AUDIT (35% OP)
                </span>
                <h1 className="text-2xl font-black tracking-tight text-slate-950 mt-1">
                  Technical Performance &amp; Scalability Audit Report
                </h1>
                <p className="text-xs text-slate-600 font-mono mt-0.5">
                  Target Service: <strong>{report.serviceId}</strong> · Report ID: {report.id}-T
                </p>
              </div>
              <div className="text-right">
                <span className="inline-block rounded bg-slate-900 text-white px-2.5 py-1 text-[10px] font-mono font-bold">
                  PAGE 1 OF 4
                </span>
                <p className="text-[10px] font-mono text-slate-400 mt-1">{report.evaluatedAt}</p>
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 space-y-1.5 text-xs">
              <span className="font-bold text-slate-900 uppercase tracking-wider text-[11px]">
                Technical Abstract
              </span>
              <p className="text-slate-600 leading-relaxed">
                This report audits the 35% Operational Performance (OP) maturity dimension across two decoupled pillars:
                <strong> 5-Component Performance P-Score (15% OP)</strong> — Latency Drift (4%), Call-Tree Fan-Out (3%),
                Throughput Efficiency (3%), Resource Efficiency (2%), and Isolation Forest ML Anomaly Detection (3%) —
                and <strong>3-Component Scalability S-Score (20% OP)</strong> — Scaling Responsiveness (7%), Resource Elasticity (6%),
                and Scaling Stability (7%), governed by the critical-component gate rule (&ge; 0.80 &rarr; cap 50.0).
              </p>
            </div>

            {/* 5-Component P-Score Table */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-4 shadow-sm">
              <h2 className="text-sm font-bold text-slate-900 uppercase tracking-wider flex items-center gap-2">
                <Activity className="h-4 w-4 text-emerald-600" />
                1. 5-Component Performance P-Score (15% OP Rubric)
              </h2>

              <div className="rounded-lg bg-slate-900 p-3.5 text-slate-100 font-mono text-xs overflow-x-auto space-y-1">
                <div className="text-emerald-400 font-bold">
                  P-Score = 100 × (1 − [w_drift·P_drift + w_fanout·P_fanout + w_thru·P_thru + w_res·P_res + w_anom·P_anom])
                </div>
                <div className="text-slate-400 text-[11px]">
                  AHP 5×5 Validation: RI = {report.ahpSummary.pRandomIndex}, CR = {report.ahpSummary.pConsistencyRatio.toFixed(4)} ({report.ahpSummary.pIsConsistent ? 'Consistent < 0.10' : 'Revise ≥ 0.10'})
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-slate-100 text-slate-600 border-b border-slate-200 uppercase">
                    <tr>
                      <th className="px-3 py-2 font-semibold">Sub-Component</th>
                      <th className="px-3 py-2 font-semibold">Weight</th>
                      <th className="px-3 py-2 font-semibold">Penalty (0–1)</th>
                      <th className="px-3 py-2 font-semibold">Deducted</th>
                      <th className="px-3 py-2 font-semibold">Health</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 text-slate-700">
                    {perfRows.map((row) => (
                      <tr key={row.label}>
                        <td className="px-3 py-2 font-medium">{row.label}</td>
                        <td className="px-3 py-2">{row.weightPct}%</td>
                        <td className="px-3 py-2 font-bold text-slate-900">{row.penalty.toFixed(3)}</td>
                        <td className="px-3 py-2 text-rose-600 font-bold">-{row.deducted.toFixed(2)} pts</td>
                        <td className="px-3 py-2 text-emerald-700 font-semibold">
                          {((1 - row.penalty) * 100).toFixed(1)}%
                        </td>
                      </tr>
                    ))}
                    <tr className="bg-slate-50 font-bold border-t-2 border-slate-300">
                      <td className="px-3 py-2.5 text-slate-900">Composite P-Score (15% OP)</td>
                      <td className="px-3 py-2.5">100.0%</td>
                      <td className="px-3 py-2.5 text-slate-900">-{report.penalties.totalPenaltyPts.toFixed(2)} pts</td>
                      <td className="px-3 py-2.5 text-emerald-700 text-sm font-black">
                        {report.overallPScore.toFixed(1)} / 100
                      </td>
                      <td className="px-3 py-2.5 text-slate-900">
                        {report.opRubricRollup.performancePts} / 15.0%
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            {/* Live Telemetry Provenance */}
            <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-2 text-xs">
              <h3 className="font-bold text-slate-900 uppercase tracking-wider text-[11px] flex items-center gap-1.5">
                <Server className="h-3.5 w-3.5 text-slate-700" />
                Live Telemetry Provenance &amp; Rollup Summary
              </h3>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[11px]">
                <div className="p-2 rounded bg-slate-50 border border-slate-200">
                  <span className="text-slate-400 block text-[9px]">Combined OP Score</span>
                  <span className="text-slate-900 font-bold">{report.overallOpScore.toFixed(1)} / 100</span>
                </div>
                <div className="p-2 rounded bg-slate-50 border border-slate-200">
                  <span className="text-slate-400 block text-[9px]">OP Rubric Points</span>
                  <span className="text-slate-900 font-bold">{report.opRubricRollup.totalOpPts} / 35.0%</span>
                </div>
                <div className="p-2 rounded bg-slate-50 border border-slate-200">
                  <span className="text-slate-400 block text-[9px]">Orchestrator</span>
                  <span className="text-slate-900 font-bold uppercase">{report.scalability.orchestrator}</span>
                </div>
                <div className="p-2 rounded bg-slate-50 border border-slate-200">
                  <span className="text-slate-400 block text-[9px]">Critical Gate</span>
                  <span className={`font-bold ${report.gateApplied ? 'text-rose-600' : 'text-emerald-700'}`}>
                    {report.gateApplied ? 'TRIGGERED (≤50)' : 'NOT TRIGGERED'}
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div className="border-t border-slate-200 pt-3 flex items-center justify-between text-[10px] text-slate-400 font-mono">
            <span>Official OP-Score Technical Audit · J26-SE-308</span>
            <span>Page 1 of 4</span>
          </div>
        </div>

        {/* PAGE 2: SLI / SLO / SLA & ERROR BUDGET */}
        <div className="a4-page w-full bg-white p-8 rounded-lg shadow-xl border border-slate-300 flex flex-col justify-between min-h-[1050px]">
          <div className="space-y-6">
            <div className="border-b-2 border-slate-900 pb-4 flex items-start justify-between">
              <div>
                <span className="text-[11px] font-mono font-bold tracking-widest text-slate-500 uppercase">
                  SECTION 2: RELIABILITY CONTRACTS
                </span>
                <h2 className="text-xl font-black tracking-tight text-slate-950 mt-1">
                  Service Level Objectives (SLO) &amp; Error Budget Governance
                </h2>
                <p className="text-xs text-slate-600 font-mono mt-0.5">
                  Microservice: <strong>{report.serviceId}</strong> · Per-Service Latency SLO: {report.sliSloSla.p95Latency.slo}ms
                </p>
              </div>
              <div className="text-right">
                <span className="inline-block rounded bg-slate-900 text-white px-2.5 py-1 text-[10px] font-mono font-bold">
                  PAGE 2 OF 4
                </span>
              </div>
            </div>

            {/* SLI / SLO / SLA Table */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3 shadow-sm">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 flex items-center gap-1.5">
                <ShieldCheck className="h-4 w-4 text-emerald-600" />
                Live SLI / SLO / SLA Compliance Matrix
              </h3>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-slate-100 text-slate-600 border-b border-slate-200 uppercase">
                    <tr>
                      <th className="px-3 py-2 font-semibold">Reliability Indicator</th>
                      <th className="px-3 py-2 font-semibold">SLI (Measured)</th>
                      <th className="px-3 py-2 font-semibold">SLO (Target)</th>
                      <th className="px-3 py-2 font-semibold">SLA (Limit)</th>
                      <th className="px-3 py-2 font-semibold">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 text-slate-700">
                    <tr>
                      <td className="px-3 py-2.5 font-medium">Service Availability</td>
                      <td className="px-3 py-2.5 font-bold">{report.sliSloSla.availability.sli}%</td>
                      <td className="px-3 py-2.5">&ge; {report.sliSloSla.availability.slo}%</td>
                      <td className="px-3 py-2.5">&ge; {report.sliSloSla.availability.sla}%</td>
                      <td className="px-3 py-2.5">
                        <span className={`inline-block rounded px-2 py-0.5 text-[10px] font-bold ${availBadge.cls}`}>
                          {availBadge.label}
                        </span>
                      </td>
                    </tr>
                    <tr>
                      <td className="px-3 py-2.5 font-medium">P95 Response Latency</td>
                      <td className="px-3 py-2.5 font-bold">{report.sliSloSla.p95Latency.sli} ms</td>
                      <td className="px-3 py-2.5">&le; {report.sliSloSla.p95Latency.slo} ms</td>
                      <td className="px-3 py-2.5">&le; {report.sliSloSla.p95Latency.sla} ms</td>
                      <td className="px-3 py-2.5">
                        <span className={`inline-block rounded px-2 py-0.5 text-[10px] font-bold ${p95Badge.cls}`}>
                          {p95Badge.label}
                        </span>
                      </td>
                    </tr>
                    <tr>
                      <td className="px-3 py-2.5 font-medium">P99 Tail Latency</td>
                      <td className="px-3 py-2.5 font-bold">{report.sliSloSla.p99Latency.sli} ms</td>
                      <td className="px-3 py-2.5">&le; {report.sliSloSla.p99Latency.slo} ms</td>
                      <td className="px-3 py-2.5">&le; {report.sliSloSla.p99Latency.sla} ms</td>
                      <td className="px-3 py-2.5">
                        <span className={`inline-block rounded px-2 py-0.5 text-[10px] font-bold ${p99Badge.cls}`}>
                          {p99Badge.label}
                        </span>
                      </td>
                    </tr>
                    <tr>
                      <td className="px-3 py-2.5 font-medium">HTTP Request Error Rate</td>
                      <td className="px-3 py-2.5 font-bold">{report.sliSloSla.errorRate.sli}%</td>
                      <td className="px-3 py-2.5">&le; {report.sliSloSla.errorRate.slo}%</td>
                      <td className="px-3 py-2.5">&le; {report.sliSloSla.errorRate.sla}%</td>
                      <td className="px-3 py-2.5">
                        <span className={`inline-block rounded px-2 py-0.5 text-[10px] font-bold ${errBadge.cls}`}>
                          {errBadge.label}
                        </span>
                      </td>
                    </tr>
                    <tr>
                      <td className="px-3 py-2.5 font-medium">
                        Apdex v1.1 (T={report.redMetrics.apdexThresholdMs}ms · {report.redMetrics.apdexMethod})
                      </td>
                      <td className="px-3 py-2.5 font-bold">{report.redMetrics.apdexScore.toFixed(3)}</td>
                      <td className="px-3 py-2.5">&ge; 0.85 (Good)</td>
                      <td className="px-3 py-2.5">&ge; 0.70 (Fair)</td>
                      <td className="px-3 py-2.5">
                        <span className={`inline-block rounded px-2 py-0.5 text-[10px] font-bold ${apdexBadge.cls}`}>
                          {report.redMetrics.apdexRating}
                        </span>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            {/* Error Budget & Release Gate */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900">
                  Error Budget Policy &amp; Release Velocity Gate
                </h3>
                <span className="font-mono text-xs font-bold text-slate-800">
                  Remaining: {report.sliSloSla.errorBudget.remainingBudgetPercent}%
                </span>
              </div>

              <div className="h-3 w-full rounded-full bg-slate-200 overflow-hidden flex">
                <div
                  className="bg-emerald-600 transition-all"
                  style={{ width: `${report.sliSloSla.errorBudget.remainingBudgetPercent}%` }}
                />
                <div
                  className="bg-rose-500 transition-all"
                  style={{ width: `${report.sliSloSla.errorBudget.consumedBudgetPercent}%` }}
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs font-mono">
                <div className="p-3 bg-white rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Total Allowed Budget</span>
                  <span className="text-sm font-bold text-slate-900">0.100% (99.9% SLO)</span>
                </div>
                <div className="p-3 bg-white rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Estimated Burn Rate</span>
                  <span className="text-sm font-bold text-slate-900">
                    {report.sliSloSla.errorBudget.burnRate}x ({report.sliSloSla.errorBudget.budgetStatus})
                  </span>
                </div>
                <div className="p-3 bg-white rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Release Policy</span>
                  <span
                    className={`text-sm font-bold ${
                      isApproved ? 'text-emerald-700' : isCanary ? 'text-amber-700' : 'text-rose-700'
                    }`}
                  >
                    {releaseRec.replace(/_/g, ' ')}
                  </span>
                </div>
              </div>

              <div
                className={`p-3 rounded-lg border text-xs space-y-1 ${
                  isApproved
                    ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
                    : isCanary
                    ? 'bg-amber-50 border-amber-200 text-amber-900'
                    : 'bg-rose-50 border-rose-200 text-rose-900'
                }`}
              >
                <span className="font-bold flex items-center gap-1.5">
                  {isApproved ? <CheckCircle2 className="h-4 w-4" /> : <AlertTriangle className="h-4 w-4" />}
                  Continuous Delivery Release Gate: {releaseRec.replace(/_/g, ' ')}
                </span>
                <p className="text-[11px]">{report.sliSloSla.errorBudget.explanation}</p>
              </div>
            </div>
          </div>

          <div className="border-t border-slate-200 pt-3 flex items-center justify-between text-[10px] text-slate-400 font-mono">
            <span>Official OP-Score Technical Audit · J26-SE-308</span>
            <span>Page 2 of 4</span>
          </div>
        </div>

        {/* PAGE 3: 3-COMPONENT SCALABILITY (S-SCORE · 20% OP) & CALL-TREE TOPOLOGY */}
        <div className="a4-page w-full bg-white p-8 rounded-lg shadow-xl border border-slate-300 flex flex-col justify-between min-h-[1050px]">
          <div className="space-y-6">
            <div className="border-b-2 border-slate-900 pb-4 flex items-start justify-between">
              <div>
                <span className="text-[11px] font-mono font-bold tracking-widest text-slate-500 uppercase">
                  SECTION 3: SCALABILITY &amp; TOPOLOGY AUDIT
                </span>
                <h2 className="text-xl font-black tracking-tight text-slate-950 mt-1">
                  3-Component Scalability (S-Score · 20% OP) &amp; Call-Tree Coupling
                </h2>
                <p className="text-xs text-slate-600 font-mono mt-0.5">
                  Microservice: <strong>{report.serviceId}</strong> · Capability: {report.scalability.autoscalingCapability}
                </p>
              </div>
              <div className="text-right">
                <span className="inline-block rounded bg-slate-900 text-white px-2.5 py-1 text-[10px] font-mono font-bold">
                  PAGE 3 OF 4
                </span>
              </div>
            </div>

            {/* 3-Component Scalability S-Score Table */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3 shadow-sm">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 flex items-center gap-1.5">
                  <Maximize2 className="h-4 w-4 text-sky-600" />
                  Scalability Dimension (S-Score · 20% OP · AHP RI = {report.ahpSummary.sRandomIndex}, CR = {report.ahpSummary.sConsistencyRatio.toFixed(4)})
                </h3>
                <span className="rounded bg-sky-100 text-sky-800 border border-sky-300 px-2 py-0.5 text-[10px] font-mono font-bold uppercase">
                  S-SCORE: {report.scalability.sScore.toFixed(1)}/100
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-slate-100 text-slate-600 border-b border-slate-200 uppercase">
                    <tr>
                      <th className="px-3 py-2 font-semibold">Scalability Signal</th>
                      <th className="px-3 py-2 font-semibold">Weight</th>
                      <th className="px-3 py-2 font-semibold">Penalty</th>
                      <th className="px-3 py-2 font-semibold">Deducted</th>
                      <th className="px-3 py-2 font-semibold">State</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 text-slate-700">
                    {scaleRows.map((row) => (
                      <tr key={row.label}>
                        <td className="px-3 py-2.5 font-medium">{row.label}</td>
                        <td className="px-3 py-2.5">{row.weightPct}%</td>
                        <td className="px-3 py-2.5 font-bold text-slate-900">{row.penalty.toFixed(3)}</td>
                        <td className="px-3 py-2.5 text-rose-600 font-bold">-{row.deducted.toFixed(2)} pts</td>
                        <td className="px-3 py-2.5 font-semibold text-slate-800">{row.level}</td>
                      </tr>
                    ))}
                    <tr className="bg-slate-50 font-bold border-t-2 border-slate-300">
                      <td className="px-3 py-2.5 text-slate-900">Composite S-Score (20% OP)</td>
                      <td className="px-3 py-2.5">100.0%</td>
                      <td className="px-3 py-2.5">-{report.scalability.penalties.totalPenaltyPts.toFixed(2)} pts</td>
                      <td className="px-3 py-2.5 text-sky-700 text-sm font-black">
                        {report.scalability.sScore.toFixed(1)} / 100
                      </td>
                      <td className="px-3 py-2.5 text-slate-900">
                        {report.opRubricRollup.scalabilityPts} / 20.0%
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-mono pt-1">
                <div className="p-2.5 bg-slate-50 rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Active Replicas</span>
                  <span className="font-bold text-slate-900">{report.scalability.podReplicaCount}</span>
                </div>
                <div className="p-2.5 bg-slate-50 rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Pod Spin-Up Lag</span>
                  <span className="font-bold text-slate-900">{report.scalability.podSpinUpLagSec}s</span>
                </div>
                <div className="p-2.5 bg-slate-50 rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">HPA Status</span>
                  <span className="font-bold text-slate-900">
                    {report.scalability.hpaConfigured === true
                      ? 'Configured'
                      : report.scalability.hpaConfigured === false
                      ? 'Not Configured'
                      : 'Unspecified'}
                  </span>
                </div>
                <div className="p-2.5 bg-slate-50 rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">HPA Trigger Events</span>
                  <span className="font-bold text-slate-900">{report.scalability.hpaTriggerEvents}</span>
                </div>
              </div>
            </div>

            {/* Distributed Tracing & Coupling Profile */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-4 shadow-sm">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 flex items-center gap-1.5">
                <GitBranch className="h-4 w-4 text-emerald-600" />
                Distributed Trace Call-Tree DAG &amp; Coupling Attenuation
              </h3>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-mono">
                <div className="p-3 bg-slate-50 rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Call-Tree Depth</span>
                  <span className="text-base font-bold text-slate-900">
                    Depth {report.tracing.maxDependencyDepth}
                  </span>
                </div>
                <div className="p-3 bg-slate-50 rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Direct Fan-Out</span>
                  <span className="text-base font-bold text-slate-900">
                    {report.tracing.directFanOutCount} Target(s)
                  </span>
                </div>
                <div className="p-3 bg-slate-50 rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Gateway Factor</span>
                  <span className="text-base font-bold text-emerald-700">
                    {report.tracing.attenuationFactor === 0.3 ? '0.3x Attenuated' : '1.0x Standard'}
                  </span>
                </div>
                <div className="p-3 bg-slate-50 rounded border border-slate-200">
                  <span className="text-slate-400 block text-[10px]">Execution Pattern</span>
                  <span className="text-xs font-bold text-slate-900">
                    {report.tracing.executionPattern}
                  </span>
                </div>
              </div>

              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 space-y-1 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-slate-900">Observed Coupling Profile:</span>
                  <span className="font-mono font-bold text-slate-800">{report.tracing.primaryBottleneck}</span>
                </div>
                <p className="text-[11px] text-slate-600 leading-relaxed">
                  Root P95 latency measured at {report.tracing.rootSpanLatencyMs}ms with tail-latency ratio{' '}
                  {report.redMetrics.tailLatencyRatio}x (P99/P95) and sequential overlap ratio{' '}
                  {(report.tracing.sequentialRatio * 100).toFixed(0)}%.
                </p>
              </div>
            </div>
          </div>

          <div className="border-t border-slate-200 pt-3 flex items-center justify-between text-[10px] text-slate-400 font-mono">
            <span>Official OP-Score Technical Audit · J26-SE-308</span>
            <span>Page 3 of 4</span>
          </div>
        </div>

        {/* PAGE 4: HISTORICAL CHECKPOINTS & LIVE REMEDIATION ROADMAP */}
        <div className="a4-page w-full bg-white p-8 rounded-lg shadow-xl border border-slate-300 flex flex-col justify-between min-h-[1050px]">
          <div className="space-y-6">
            <div className="border-b-2 border-slate-900 pb-4 flex items-start justify-between">
              <div>
                <span className="text-[11px] font-mono font-bold tracking-widest text-slate-500 uppercase">
                  SECTION 4: AUDIT HISTORY &amp; REMEDIATION ROADMAP
                </span>
                <h2 className="text-xl font-black tracking-tight text-slate-950 mt-1">
                  MongoDB Track Record &amp; Triggered Optimization Actions
                </h2>
                <p className="text-xs text-slate-600 font-mono mt-0.5">
                  Collection: <code>pscore_reports</code> · Microservice: <strong>{report.serviceId}</strong>
                </p>
              </div>
              <div className="text-right">
                <span className="inline-block rounded bg-slate-900 text-white px-2.5 py-1 text-[10px] font-mono font-bold">
                  PAGE 4 OF 4
                </span>
              </div>
            </div>

            {/* MongoDB Historical Audit Table */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3 shadow-sm">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 flex items-center gap-1.5">
                  <Database className="h-4 w-4 text-emerald-600" />
                  Historical Audit Checkpoints Recorded in Database
                </h3>
                <span className="text-[10px] font-mono text-slate-500">
                  {history.length} Record(s) Stored
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-slate-100 text-slate-600 border-b border-slate-200 uppercase">
                    <tr>
                      <th className="px-3 py-2 font-semibold">Audit Checkpoint</th>
                      <th className="px-3 py-2 font-semibold">P-Score</th>
                      <th className="px-3 py-2 font-semibold">S-Score</th>
                      <th className="px-3 py-2 font-semibold">P95 Latency</th>
                      <th className="px-3 py-2 font-semibold">Release Gate</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 text-slate-700">
                    {history.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="px-3 py-3 text-center text-slate-400">
                          No prior checkpoints saved in MongoDB yet.
                        </td>
                      </tr>
                    ) : (
                      history.slice(0, 5).map((item, idx) => {
                        const itemGate = item.sliSloSla?.errorBudget?.releaseRecommendation || 'RECORDED';
                        return (
                          <tr key={idx}>
                            <td className="px-3 py-2 text-slate-500">
                              {item.evaluatedAt || new Date(item.timestampMs || Date.now()).toLocaleTimeString()}
                            </td>
                            <td className="px-3 py-2 font-bold text-slate-900">
                              {typeof item.overallPScore === 'number'
                                ? `${item.overallPScore.toFixed(1)}/100`
                                : `${item.pScore ?? '--'}`}
                            </td>
                            <td className="px-3 py-2 font-bold text-sky-700">
                              {typeof item.overallSScore === 'number' ? `${item.overallSScore.toFixed(1)}/100` : '--'}
                            </td>
                            <td className="px-3 py-2">
                              {item.sliSloSla?.p95Latency?.sli != null
                                ? `${item.sliSloSla.p95Latency.sli} ms`
                                : item.cards?.speed?.value || '--'}
                            </td>
                            <td className="px-3 py-2 font-bold text-slate-700">
                              {String(itemGate).replace(/_/g, ' ')}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Live Triggered Remediation Plan */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3 shadow-sm">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900">
                Live Triggered Remediation Actions ({report.topActions.length})
              </h3>
              <div className="space-y-2.5 text-xs">
                {report.topActions.map((action, idx) => (
                  <div key={`${action.ruleId || idx}-${idx}`} className="p-3 bg-slate-50 rounded border border-slate-200 space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-slate-900">
                        {idx + 1}. {action.title}
                      </span>
                      <span className="font-mono text-[10px] font-bold text-emerald-700">
                        {action.expectedImpact} ({action.priority})
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-600 leading-relaxed">{action.description}</p>
                  </div>
                ))}
              </div>
            </div>

            {/* Academic References */}
            <div className="border-t border-slate-200 pt-3 space-y-1 text-[10px] text-slate-500">
              <span className="font-bold text-slate-700 block uppercase">Research Methodology References:</span>
              <ul className="list-disc list-inside space-y-0.5">
                <li>Saaty, T. L. (1980). <em>The Analytic Hierarchy Process</em>. McGraw-Hill. (CR &lt; 0.10 validation).</li>
                <li>Cao, J., &amp; Long, X. (2022). Pod startup noise suppression in microservice anomaly detection (90s pre-filter rule).</li>
                <li>Liu, F. T., Ting, K. M., &amp; Zhou, Z. H. (2008). <em>Isolation Forest</em>. IEEE ICDM.</li>
                <li>Beyer, B., et al. (2016). <em>Site Reliability Engineering</em>. O&apos;Reilly.</li>
              </ul>
            </div>
          </div>

          <div className="border-t border-slate-200 pt-3 flex items-center justify-between text-[10px] text-slate-400 font-mono">
            <span>Official OP-Score Technical Audit · J26-SE-308</span>
            <span>Page 4 of 4 · Final Signoff</span>
          </div>
        </div>
      </div>
    </div>
  );
};
