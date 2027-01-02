import React, { useEffect, useState } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import {
  Printer,
  ArrowLeft,
  FileCode,
  Zap,
  Shield,
  Maximize2,
  Search,
  TrendingUp,
  Sparkles
} from 'lucide-react';
import { ReportService } from '../services/reportService';
import type { PScoreExecutiveReport } from '../services/reportService';

/**
 * Standalone printable Executive Summary Report (/reports/summary)
 * backed strictly by live 5-Component P-Score (15%) + 3-Component S-Score (20%) telemetry.
 */
function cardBadge(status: 'GOOD' | 'WATCH' | 'CRITICAL') {
  if (status === 'GOOD') {
    return { cls: 'bg-emerald-100 text-emerald-800', label: 'Good' };
  }
  if (status === 'WATCH') {
    return { cls: 'bg-amber-100 text-amber-800', label: 'Watch' };
  }
  return { cls: 'bg-rose-100 text-rose-800', label: 'Critical' };
}

function releaseGateStyle(rec: PScoreExecutiveReport['sliSloSla']['errorBudget']['releaseRecommendation']) {
  if (rec === 'SAFE_TO_DEPLOY') {
    return { cls: 'bg-emerald-100 border-emerald-300 text-emerald-800', label: 'SAFE TO DEPLOY' };
  }
  if (rec === 'PROCEED_WITH_CANARY') {
    return { cls: 'bg-amber-100 border-amber-300 text-amber-800', label: 'CANARY ONLY' };
  }
  return { cls: 'bg-rose-100 border-rose-300 text-rose-800', label: 'RELEASE FREEZE' };
}

export const PScoreSummaryReportPage: React.FC = () => {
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
        console.error('Failed to load summary report:', err);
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
      }, 400);
      return () => clearTimeout(timer);
    }
  }, [loading, report, autoPrint]);

  const prevRun = history.length > 0 ? history[0] : null;
  const prevScore = prevRun?.overallOpScore ?? prevRun?.overallPScore ?? prevRun?.pScore ?? null;
  const scoreDelta =
    report && prevScore !== null
      ? Math.round((report.overallOpScore - Number(prevScore)) * 10) / 10
      : null;

  if (loading || !report) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-100 font-sans text-slate-700">
        <div className="flex flex-col items-center gap-3">
          <div className="h-8 w-8 animate-spin rounded-full border-4 border-emerald-500 border-t-transparent" />
          <p className="text-sm font-medium">Generating Executive Summary Report...</p>
        </div>
      </div>
    );
  }

  const gate = releaseGateStyle(report.sliSloSla.errorBudget.releaseRecommendation);
  const speedBadge = cardBadge(report.cards.speed.status);
  const relBadge = cardBadge(report.cards.reliability.status);
  const scaleBadge = cardBadge(report.cards.scalability.status);
  const healthBadge = cardBadge(report.cards.health.status);
  const gaugeColor =
    report.overallOpScore >= 85
      ? 'bg-emerald-600'
      : report.overallOpScore >= 70
      ? 'bg-sky-600'
      : report.overallOpScore >= 50
      ? 'bg-amber-600'
      : 'bg-rose-600';

  return (
    <div className="min-h-screen bg-slate-200/70 p-4 sm:p-8 font-sans antialiased text-slate-900 flex flex-col items-center">
      <style>{`
        @page {
          size: A4 portrait;
          margin: 10mm;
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
          .page-sheet {
            box-shadow: none !important;
            border: none !important;
            padding: 0 !important;
            width: 100% !important;
            max-width: 100% !important;
            margin: 0 !important;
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
            to={`/reports/technical?service=${encodeURIComponent(report.serviceId)}`}
            className="inline-flex items-center gap-1.5 text-xs text-amber-300 hover:text-amber-200 font-medium underline"
          >
            <FileCode className="h-3.5 w-3.5" /> View Technical Report (4 Pages)
          </Link>
          <button
            type="button"
            onClick={() => window.print()}
            className="inline-flex items-center gap-1.5 rounded bg-emerald-500 px-3.5 py-1.5 text-xs font-bold text-slate-950 shadow hover:bg-emerald-400 transition-all"
          >
            <Printer className="h-3.5 w-3.5" /> Print / Save PDF
          </button>
        </div>
      </div>

      {/* A4 PAPER SHEET */}
      <div className="page-sheet w-full max-w-[794px] bg-white p-8 rounded-lg shadow-xl border border-slate-300 flex flex-col justify-between min-h-[1050px]">
        <div className="space-y-6">
          {/* Header */}
          <div className="border-b-2 border-slate-900 pb-4 flex items-start justify-between">
            <div>
              <span className="text-[11px] font-mono font-bold tracking-widest text-emerald-700 uppercase">
                EXECUTIVE OPERATIONAL PERFORMANCE BRIEF (35% OP)
              </span>
              <h1 className="text-2xl font-black tracking-tight text-slate-950 mt-0.5">
                {report.serviceId}
              </h1>
              <p className="text-xs text-slate-500 font-mono mt-0.5">
                Evaluated: {report.evaluatedAt} · Report ID: {report.id}
              </p>
            </div>
            <div className="text-right">
              <span className="inline-block rounded bg-slate-100 border border-slate-300 px-2 py-0.5 text-[10px] font-mono font-semibold text-slate-700">
                P-SCORE (15%) + S-SCORE (20%)
              </span>
              <p className="text-[10px] font-mono text-slate-400 mt-1">1-Page Executive Summary</p>
            </div>
          </div>

          {/* LAYER 1: GLANCE */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-5">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-6">
              <div className="flex items-center gap-5">
                <div className={`flex flex-col items-center justify-center h-20 w-20 rounded-xl ${gaugeColor} text-white shadow-sm shrink-0`}>
                  <span className="text-2xl font-black font-mono leading-none">
                    {report.overallOpScore.toFixed(1)}
                  </span>
                  <span className="text-[9px] font-mono uppercase font-bold tracking-wider mt-1 opacity-90">
                    OP / 100
                  </span>
                </div>

                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-lg font-bold text-slate-900">
                      {report.verdict.levelLabel}
                    </h2>
                    {scoreDelta !== null && (
                      <span
                        className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-bold font-mono ${
                          scoreDelta >= 0
                            ? 'bg-emerald-100 border-emerald-300 text-emerald-800'
                            : 'bg-rose-100 border-rose-300 text-rose-800'
                        }`}
                      >
                        <TrendingUp className="h-3 w-3 mr-0.5" />
                        {scoreDelta >= 0 ? `+${scoreDelta}` : scoreDelta} pts
                      </span>
                    )}
                  </div>
                  <p className="text-xs font-mono text-slate-700">
                    P-Score: <strong>{report.overallPScore.toFixed(1)}/100</strong> ({report.opRubricRollup.performancePts}/15%) · S-Score: <strong>{report.overallSScore.toFixed(1)}/100</strong> ({report.opRubricRollup.scalabilityPts}/20%) · Combined: <strong>{report.opRubricRollup.totalOpPts}/35%</strong>
                  </p>
                  <p className="text-xs text-slate-600 leading-relaxed italic">
                    &ldquo;{report.verdict.oneSentenceVerdict}&rdquo;
                  </p>
                </div>
              </div>

              <div className="flex sm:flex-col items-center sm:items-end justify-between border-t sm:border-t-0 pt-2 sm:pt-0 border-slate-200 shrink-0">
                <span className="text-[10px] font-mono text-slate-500 uppercase tracking-wider">
                  Release Gate
                </span>
                <span className={`rounded border px-2.5 py-1 text-xs font-bold uppercase font-mono mt-1 shadow-sm ${gate.cls}`}>
                  {gate.label}
                </span>
              </div>
            </div>
          </div>

          {/* LAYER 2: 4 LIVE CATEGORY CARDS */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="rounded-lg border border-slate-200 bg-white p-3.5 shadow-sm space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 text-xs font-bold text-slate-800">
                  <Zap className="h-3.5 w-3.5 text-emerald-600" /> Speed
                </span>
                <span className={`rounded px-1.5 py-0.2 text-[10px] font-bold ${speedBadge.cls}`}>
                  {speedBadge.label}
                </span>
              </div>
              <div className="text-xl font-black font-mono text-slate-950">
                {report.cards.speed.value}
              </div>
              <p className="text-[11px] font-semibold text-slate-700">
                {report.cards.speed.context}
              </p>
              <p className="text-[9px] text-slate-400 font-mono border-t border-slate-100 pt-1">
                {report.cards.speed.techDetail}
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-3.5 shadow-sm space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 text-xs font-bold text-slate-800">
                  <Shield className="h-3.5 w-3.5 text-emerald-600" /> Reliability
                </span>
                <span className={`rounded px-1.5 py-0.2 text-[10px] font-bold ${relBadge.cls}`}>
                  {relBadge.label}
                </span>
              </div>
              <div className="text-xl font-black font-mono text-slate-950">
                {report.cards.reliability.value}
              </div>
              <p className="text-[11px] font-semibold text-slate-700">
                {report.cards.reliability.context}
              </p>
              <p className="text-[9px] text-slate-400 font-mono border-t border-slate-100 pt-1">
                {report.cards.reliability.techDetail}
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-3.5 shadow-sm space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 text-xs font-bold text-slate-800">
                  <Maximize2 className="h-3.5 w-3.5 text-sky-600" /> Scalability
                </span>
                <span className={`rounded px-1.5 py-0.2 text-[10px] font-bold ${scaleBadge.cls}`}>
                  {scaleBadge.label}
                </span>
              </div>
              <div className="text-xl font-black font-mono text-slate-950">
                {report.cards.scalability.value}
              </div>
              <p className="text-[11px] font-semibold text-slate-700">
                {report.cards.scalability.context}
              </p>
              <p className="text-[9px] text-slate-400 font-mono border-t border-slate-100 pt-1">
                {report.cards.scalability.techDetail}
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-3.5 shadow-sm space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 text-xs font-bold text-slate-800">
                  <Search className="h-3.5 w-3.5 text-emerald-600" /> Budget
                </span>
                <span className={`rounded px-1.5 py-0.2 text-[10px] font-bold ${healthBadge.cls}`}>
                  {healthBadge.label}
                </span>
              </div>
              <div className="text-xl font-black font-mono text-slate-950">
                {report.cards.health.value}
              </div>
              <div className="h-1.5 w-full rounded-full bg-slate-200 overflow-hidden">
                <div
                  className={`h-full rounded-full ${
                    report.cards.health.percentLeft >= 50
                      ? 'bg-emerald-600'
                      : report.cards.health.percentLeft >= 20
                      ? 'bg-amber-500'
                      : 'bg-rose-600'
                  }`}
                  style={{ width: `${report.cards.health.percentLeft}%` }}
                />
              </div>
              <p className="text-[9px] text-slate-400 font-mono border-t border-slate-100 pt-1">
                {report.cards.health.context} · {report.cards.health.techDetail}
              </p>
            </div>
          </div>

          {/* LIVE SCORE TREND (Real pScoreHistory snapshots only) */}
          <div className="rounded-lg border border-slate-200 bg-slate-50/50 p-4 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-bold text-slate-800 flex items-center gap-1.5">
                <TrendingUp className="h-4 w-4 text-emerald-600" />
                Recorded Evaluation Trend ({report.recentHistory.length} Snapshot{report.recentHistory.length === 1 ? '' : 's'})
              </span>
              <span className="text-[11px] font-mono text-slate-700 font-semibold">
                {report.maturityTier.shortLabel}
              </span>
            </div>
            {report.recentHistory.length === 0 ? (
              <p className="text-xs text-slate-500 py-2">
                Single evaluation captured. Trend bars populate automatically as 1-minute snapshots are recorded.
              </p>
            ) : (
              <div className="flex items-end gap-3 h-16 pt-2">
                {report.recentHistory.map((point, idx) => {
                  const scoreVal = point.opScore ?? point.pScore;
                  const isLast = idx === report.recentHistory.length - 1;
                  return (
                    <div key={`${point.label}-${idx}`} className="flex-1 flex flex-col items-center gap-1">
                      <div
                        className={`w-full rounded-t transition-all ${
                          isLast ? 'bg-emerald-600' : 'bg-slate-300'
                        }`}
                        style={{ height: `${Math.max(4, (scoreVal / 100) * 40)}px` }}
                      />
                      <span className="text-[9px] font-mono text-slate-600">
                        {scoreVal.toFixed(1)} · {point.label}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* LAYER 3: LIVE TOP ACTIONS */}
          <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-3 shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-200 pb-2">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 flex items-center gap-1.5">
                <Sparkles className="h-4 w-4 text-amber-500" />
                Prioritized Remediation Actions (Live Telemetry Rules)
              </h3>
              {report.estimatedTotalGainPts > 0 && (
                <span className="text-[10px] font-mono font-semibold text-emerald-700">
                  Projected Service Gain: +{report.estimatedTotalGainPts.toFixed(1)} pts
                </span>
              )}
            </div>

            <div className="space-y-2">
              {report.topActions.map((action, idx) => (
                <div
                  key={`${action.ruleId || idx}-${idx}`}
                  className="flex items-center justify-between gap-3 rounded-lg border border-slate-100 bg-slate-50/60 p-2.5 text-xs"
                >
                  <div className="flex items-center gap-3">
                    <span className="flex h-5 w-5 items-center justify-center rounded-full bg-slate-900 text-white font-mono font-bold text-[10px] shrink-0">
                      {idx + 1}
                    </span>
                    <div>
                      <span className="font-bold text-slate-900">{action.title}</span>
                      <p className="text-[11px] text-slate-500">{action.description}</p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className="text-[10px] font-mono font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded px-1.5 py-0.5">
                      {action.expectedImpact}
                    </span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[9px] font-bold uppercase font-mono ${
                        action.priority === 'High'
                          ? 'bg-rose-100 text-rose-700 border border-rose-200'
                          : action.priority === 'Medium'
                          ? 'bg-amber-100 text-amber-800 border border-amber-200'
                          : 'bg-slate-200 text-slate-700'
                      }`}
                    >
                      {action.priority}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Official Document Footer */}
        <div className="border-t border-slate-200 pt-3 flex items-center justify-between text-[10px] text-slate-400 font-mono">
          <span>
            See Technical Report <strong>{report.id}-T</strong> for full 5P + 3S engineering audit.
          </span>
          <span>
            Page 1 of 1 · Official OP-Score Audit · J26-SE-308
          </span>
        </div>
      </div>
    </div>
  );
};
