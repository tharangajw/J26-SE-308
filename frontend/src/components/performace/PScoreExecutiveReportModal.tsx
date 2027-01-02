import React, { useState, useEffect } from 'react';
import {
  FileText,
  Printer,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Zap,
  X,
  Database,
  ChevronDown,
  ChevronRight,
  TrendingUp,
  TrendingDown,
  Shield,
  Maximize2,
  Gauge,
  Sparkles
} from 'lucide-react';
import type { PScoreExecutiveReport, MetricThreshold } from '../../services/reportService';
import { ReportService } from '../../services/reportService';

/**
 * 3-layer Operational Performance Executive Report modal (35% OP = 5-Component P-Score 15% +
 * 3-Component Scalability S-Score 20%, dynamic SLI/SLO/SLA compliance, live recommendations,
 * and MongoDB persistence with PDF/print export support).
 */
interface Props {
  isOpen: boolean;
  onClose: () => void;
  report: PScoreExecutiveReport | null;
  onSavedNotification?: () => void;
}

const getStatusColor = (status: 'GOOD' | 'WATCH' | 'CRITICAL') => {
  if (status === 'GOOD') {
    return {
      text: 'text-emerald-400',
      bg: 'bg-emerald-500/10',
      bar: 'bg-emerald-400',
      border: 'border-emerald-500/30',
      badge: 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/40',
      dot: '🟢',
      label: 'Good',
    };
  }
  if (status === 'WATCH') {
    return {
      text: 'text-amber-400',
      bg: 'bg-amber-500/10',
      bar: 'bg-amber-400',
      border: 'border-amber-500/30',
      badge: 'bg-amber-500/20 text-amber-400 border border-amber-500/40',
      dot: '🟡',
      label: 'Watch',
    };
  }
  return {
    text: 'text-rose-400',
    bg: 'bg-rose-500/10',
    bar: 'bg-rose-400',
    border: 'border-rose-500/30',
    badge: 'bg-rose-500/20 text-rose-400 border border-rose-500/40',
    dot: '🔴',
    label: 'Critical',
  };
};

const getVerdictStyle = (badge: 'EXCELLENT' | 'GOOD' | 'WATCH' | 'CRITICAL') => {
  if (badge === 'EXCELLENT' || badge === 'GOOD') {
    return {
      text: 'text-emerald-400',
      gauge: 'border-emerald-500/40 bg-emerald-500/5',
      pill: 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/40',
      icon: <CheckCircle2 className="h-3.5 w-3.5" />,
    };
  }
  if (badge === 'WATCH') {
    return {
      text: 'text-amber-400',
      gauge: 'border-amber-500/40 bg-amber-500/5',
      pill: 'bg-amber-500/20 text-amber-400 border border-amber-500/40',
      icon: <AlertTriangle className="h-3.5 w-3.5" />,
    };
  }
  return {
    text: 'text-rose-400',
    gauge: 'border-rose-500/40 bg-rose-500/5',
    pill: 'bg-rose-500/20 text-rose-400 border border-rose-500/40',
    icon: <XCircle className="h-3.5 w-3.5" />,
  };
};

const getReleaseGateStyle = (
  rec: 'SAFE_TO_DEPLOY' | 'PROCEED_WITH_CANARY' | 'RELEASE_FREEZE'
) => {
  if (rec === 'SAFE_TO_DEPLOY') {
    return {
      classes: 'bg-emerald-500/15 border-emerald-500/30 text-emerald-400',
      label: '✓ SAFE TO DEPLOY',
    };
  }
  if (rec === 'PROCEED_WITH_CANARY') {
    return {
      classes: 'bg-amber-500/15 border-amber-500/30 text-amber-400',
      label: '⚠ PROCEED WITH CANARY',
    };
  }
  return {
    classes: 'bg-rose-500/15 border-rose-500/30 text-rose-400',
    label: '✕ RELEASE FREEZE',
  };
};

const getComplianceStyle = (status: MetricThreshold['status']) => {
  if (status === 'COMPLIANT') return { text: 'text-emerald-400', label: '✓ COMPLIANT' };
  if (status === 'AT_RISK') return { text: 'text-amber-400', label: '⚠ AT RISK' };
  return { text: 'text-rose-400', label: '✕ BREACHED' };
};

const getHistoryGateStyle = (rec?: string) => {
  if (rec === 'SAFE_TO_DEPLOY') return { text: 'text-emerald-400', label: '✓ SAFE' };
  if (rec === 'PROCEED_WITH_CANARY') return { text: 'text-amber-400', label: '⚠ CANARY' };
  if (rec === 'RELEASE_FREEZE') return { text: 'text-rose-400', label: '✕ FREEZE' };
  return { text: 'text-text-muted', label: '—' };
};

export const PScoreExecutiveReportModal: React.FC<Props> = ({
  isOpen,
  onClose,
  report,
  onSavedNotification,
}) => {
  const [isSaving, setIsSaving] = useState(false);
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [dbHistory, setDbHistory] = useState<any[]>([]);
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [showTechnicalDetails, setShowTechnicalDetails] = useState(false);

  useEffect(() => {
    if (isOpen && report?.serviceId) {
      setIsLoadingHistory(true);
      ReportService.getHistory(report.serviceId)
        .then((items) => setDbHistory(items))
        .catch(() => {})
        .finally(() => setIsLoadingHistory(false));
    }
  }, [isOpen, report?.serviceId]);

  if (!isOpen || !report) return null;

  const handlePrint = () => {
    setShowTechnicalDetails(true);
    setTimeout(() => {
      window.print();
    }, 150);
  };

  const handleSaveToMongo = async () => {
    setIsSaving(true);
    try {
      const res = await ReportService.saveReport(report);
      if (res.success) {
        setSaveSuccess(true);
        if (onSavedNotification) onSavedNotification();
        ReportService.getHistory(report.serviceId).then((items) => setDbHistory(items));
        setTimeout(() => setSaveSuccess(false), 3000);
      }
    } finally {
      setIsSaving(false);
    }
  };

  const verdictStyle = getVerdictStyle(report.verdict.statusBadge);
  const gateStyle = getReleaseGateStyle(report.sliSloSla.errorBudget.releaseRecommendation);
  const speedStyles = getStatusColor(report.cards.speed.status);
  const relStyles = getStatusColor(report.cards.reliability.status);
  const scaleStyles = getStatusColor(report.cards.scalability.status);
  const healthStyles = getStatusColor(report.cards.health.status);

  const availStyle = getComplianceStyle(report.sliSloSla.availability.status);
  const p95Style = getComplianceStyle(report.sliSloSla.p95Latency.status);
  const p99Style = getComplianceStyle(report.sliSloSla.p99Latency.status);
  const errStyle = getComplianceStyle(report.sliSloSla.errorRate.status);

  const sliStatuses = [
    report.sliSloSla.availability.status,
    report.sliSloSla.p95Latency.status,
    report.sliSloSla.p99Latency.status,
    report.sliSloSla.errorRate.status,
  ];
  const compliantCount = sliStatuses.filter((s) => s === 'COMPLIANT').length;
  const totalIndicators = sliStatuses.length;
  const compliancePercent = Math.round((compliantCount / totalIndicators) * 100);
  const slaSummaryColor =
    compliancePercent === 100
      ? 'text-emerald-400'
      : compliancePercent >= 50
      ? 'text-amber-400'
      : 'text-rose-400';

  // Compute real delta vs previous recorded checkpoint
  const prevRun = dbHistory.length > 0 ? dbHistory[0] : null;
  const prevDbScore = prevRun?.overallOpScore ?? prevRun?.overallPScore ?? prevRun?.pScore ?? null;
  const prevEnginePoint =
    prevDbScore === null && report.recentHistory.length >= 2
      ? report.recentHistory[report.recentHistory.length - 2]
      : null;
  const prevScore =
    prevDbScore !== null
      ? Number(prevDbScore)
      : prevEnginePoint
      ? prevEnginePoint.opScore ?? prevEnginePoint.pScore
      : null;
  const scoreDelta =
    prevScore !== null && Number.isFinite(prevScore)
      ? Math.round((report.overallOpScore - prevScore) * 10) / 10
      : null;

  const nextLevel = Math.min(4, report.maturityTier.level + 1);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-3 md:p-6 overflow-y-auto">
      {/* High-Resolution Clean Print / PDF Styling */}
      <style>{`
        @media print {
          body * {
            visibility: hidden;
          }
          #printable-report, #printable-report * {
            visibility: visible;
          }
          #printable-report {
            position: absolute;
            left: 0;
            top: 0;
            width: 100%;
            background: #ffffff !important;
            color: #0f172a !important;
            padding: 16px;
            font-size: 12px;
          }
          .no-print {
            display: none !important;
          }
          .print-card {
            border: 1px solid #cbd5e1 !important;
            background: #ffffff !important;
            color: #0f172a !important;
          }
          .print-text-dark {
            color: #0f172a !important;
          }
          .print-text-muted {
            color: #475569 !important;
          }
          .print-page-break {
            page-break-before: always;
            break-before: page;
          }
        }
      `}</style>

      <div
        id="printable-report"
        className="relative w-full max-w-4xl rounded-2xl border border-border bg-slate-950 p-6 md:p-8 text-text-primary shadow-2xl space-y-6 max-h-[92vh] overflow-y-auto"
      >
        {/* Top Control Bar (Hidden in Print/PDF) */}
        <div className="no-print flex items-center justify-between border-b border-border/80 pb-4">
          <div className="flex items-center gap-2">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-400 border border-emerald-500/30">
              <FileText className="h-4 w-4" />
            </span>
            <div>
              <span className="text-[11px] font-mono uppercase tracking-widest text-text-muted">
                Executive Operational Performance Audit (35% OP)
              </span>
              <h2 className="text-base font-bold text-text-primary">
                {report.serviceId}
              </h2>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleSaveToMongo}
              disabled={isSaving}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all ${
                saveSuccess
                  ? 'bg-emerald-500 text-slate-950'
                  : 'bg-surface-secondary text-text-primary border border-border hover:bg-surface-secondary/80'
              }`}
            >
              <Database className="h-3.5 w-3.5 text-brand-perf" />
              {saveSuccess ? 'Saved to MongoDB!' : isSaving ? 'Saving...' : 'Save to DB'}
            </button>

            <button
              type="button"
              onClick={handlePrint}
              className="inline-flex items-center gap-1.5 rounded-lg bg-brand-perf px-3.5 py-1.5 text-xs font-bold text-slate-950 hover:bg-brand-perf/90 shadow-sm"
            >
              <Printer className="h-3.5 w-3.5" />
              Export PDF
            </button>

            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-text-muted hover:bg-surface-secondary hover:text-text-primary"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* LAYER 1: GLANCE */}
        <div className="rounded-xl border border-border bg-surface p-6 print-card space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex items-center gap-2">
              <span className="font-mono font-bold uppercase text-text-primary print-text-dark text-sm">
                {report.serviceId}
              </span>
              <span className="text-text-muted">•</span>
              <span className="text-text-muted font-mono">{report.evaluatedAt}</span>
            </div>
            <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold ${verdictStyle.pill}`}>
              {verdictStyle.icon} {report.verdict.headline}
            </span>
          </div>

          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-6 pt-2">
            <div className="flex items-center gap-5">
              {/* Big Score Gauge Display */}
              <div className={`flex flex-col items-center justify-center h-24 w-24 rounded-2xl border-2 ${verdictStyle.gauge} print-card shrink-0`}>
                <span className={`text-3xl font-black font-mono tracking-tight ${verdictStyle.text} print-text-dark`}>
                  {report.hasTelemetry ? report.overallOpScore.toFixed(0) : '—'}
                </span>
                <span className="text-[10px] font-mono text-text-muted print-text-muted uppercase font-semibold">
                  OP / 100
                </span>
              </div>

              {/* Title & 1-Sentence Verdict */}
              <div className="space-y-1 max-w-lg">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-lg font-bold text-text-primary print-text-dark">
                    {report.verdict.levelLabel}
                  </h3>
                  {scoreDelta !== null && (
                    <span
                      className={`inline-flex items-center font-mono text-xs font-semibold ${
                        scoreDelta >= 0 ? 'text-emerald-400' : 'text-rose-400'
                      }`}
                    >
                      {scoreDelta >= 0 ? (
                        <TrendingUp className="h-3 w-3 mr-0.5" />
                      ) : (
                        <TrendingDown className="h-3 w-3 mr-0.5" />
                      )}
                      {scoreDelta >= 0 ? `+${scoreDelta.toFixed(1)}` : scoreDelta.toFixed(1)} pts
                    </span>
                  )}
                </div>
                <p className="text-xs text-text-secondary print-text-muted leading-relaxed">
                  &ldquo;{report.verdict.oneSentenceVerdict}&rdquo;
                </p>
              </div>
            </div>

            {/* Safety Release Gate pill (Dynamic) */}
            <div className="flex sm:flex-col items-center sm:items-end justify-between border-t sm:border-t-0 pt-2 sm:pt-0 border-border/60 shrink-0">
              <span className="text-[11px] text-text-muted print-text-muted font-mono">
                Release Gate
              </span>
              <span className={`rounded-md border px-2.5 py-1 text-xs font-bold uppercase font-mono mt-1 ${gateStyle.classes}`}>
                {gateStyle.label}
              </span>
            </div>
          </div>

          {/* 35% Operational Performance Rollup Strip */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 border-t border-border/50 pt-3 font-mono text-xs">
            <div className="rounded-lg border border-border/60 bg-surface-secondary/30 px-3 py-2 flex items-center justify-between print-card">
              <span className="text-text-muted">P-Score (15%)</span>
              <strong className="text-text-primary print-text-dark">
                {report.hasTelemetry
                  ? `${report.overallPScore.toFixed(1)} (${report.opRubricRollup.performancePts}/15)`
                  : '—'}
              </strong>
            </div>
            <div className="rounded-lg border border-border/60 bg-surface-secondary/30 px-3 py-2 flex items-center justify-between print-card">
              <span className="text-text-muted">S-Score (20%)</span>
              <strong className="text-text-primary print-text-dark">
                {report.hasTelemetry
                  ? `${report.overallSScore.toFixed(1)} (${report.opRubricRollup.scalabilityPts}/20)`
                  : '—'}
              </strong>
            </div>
            <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 flex items-center justify-between print-card">
              <span className="text-emerald-300 print-text-muted">OP Rollup (35%)</span>
              <strong className="text-emerald-300 print-text-dark">
                {report.hasTelemetry
                  ? `${report.overallOpScore.toFixed(1)}% (${report.opRubricRollup.totalOpPts}/35)`
                  : '—'}
              </strong>
            </div>
          </div>
        </div>

        {/* LAYER 2: 4 Live Telemetry Category Cards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
          {/* Card 1: Speed */}
          <div className={`rounded-xl border ${speedStyles.border} bg-surface p-4 print-card space-y-2`}>
            <div className="flex items-center justify-between text-xs">
              <span className="flex items-center gap-1.5 font-bold text-text-primary print-text-dark">
                <Zap className={`h-4 w-4 ${speedStyles.text}`} /> Speed
              </span>
              <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${speedStyles.badge}`}>
                {speedStyles.dot} {speedStyles.label}
              </span>
            </div>
            <div className="text-2xl font-black font-mono text-text-primary print-text-dark">
              {report.cards.speed.value}
            </div>
            <p className={`text-[11px] font-semibold font-mono ${speedStyles.text}`}>
              {report.cards.speed.context}
            </p>
            <p className="text-[10px] text-text-muted print-text-muted border-t border-border/40 pt-1.5 font-mono">
              {report.cards.speed.techDetail}
            </p>
          </div>

          {/* Card 2: Reliability */}
          <div className={`rounded-xl border ${relStyles.border} bg-surface p-4 print-card space-y-2`}>
            <div className="flex items-center justify-between text-xs">
              <span className="flex items-center gap-1.5 font-bold text-text-primary print-text-dark">
                <Shield className={`h-4 w-4 ${relStyles.text}`} /> Reliability
              </span>
              <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${relStyles.badge}`}>
                {relStyles.dot} {relStyles.label}
              </span>
            </div>
            <div className="text-2xl font-black font-mono text-text-primary print-text-dark">
              {report.cards.reliability.value}
            </div>
            <p className={`text-[11px] font-semibold font-mono ${relStyles.text}`}>
              {report.cards.reliability.context}
            </p>
            <p className="text-[10px] text-text-muted print-text-muted border-t border-border/40 pt-1.5 font-mono">
              {report.cards.reliability.techDetail}
            </p>
          </div>

          {/* Card 3: Scalability (S-Score) */}
          <div className={`rounded-xl border ${scaleStyles.border} bg-surface p-4 print-card space-y-2`}>
            <div className="flex items-center justify-between text-xs">
              <span className="flex items-center gap-1.5 font-bold text-text-primary print-text-dark">
                <Maximize2 className={`h-4 w-4 ${scaleStyles.text}`} /> Scalability
              </span>
              <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${scaleStyles.badge}`}>
                {scaleStyles.dot} {scaleStyles.label}
              </span>
            </div>
            <div className="text-2xl font-black font-mono text-text-primary print-text-dark">
              {report.cards.scalability.value}
            </div>
            <p className={`text-[11px] font-semibold font-mono ${scaleStyles.text}`}>
              {report.cards.scalability.context}
            </p>
            <p className="text-[10px] text-text-muted print-text-muted border-t border-border/40 pt-1.5 font-mono">
              {report.cards.scalability.techDetail}
            </p>
          </div>

          {/* Card 4: Error Budget / Safety Margin */}
          <div className={`rounded-xl border ${healthStyles.border} bg-surface p-4 print-card space-y-2`}>
            <div className="flex items-center justify-between text-xs">
              <span className="flex items-center gap-1.5 font-bold text-text-primary print-text-dark">
                <Gauge className={`h-4 w-4 ${healthStyles.text}`} /> Safety Margin
              </span>
              <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${healthStyles.badge}`}>
                {healthStyles.dot} {healthStyles.label}
              </span>
            </div>
            <div className="text-2xl font-black font-mono text-text-primary print-text-dark">
              {report.cards.health.value}
            </div>
            <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
              <div
                className={`h-full ${healthStyles.bar} rounded-full`}
                style={{ width: `${Math.max(0, Math.min(100, report.cards.health.percentLeft))}%` }}
              />
            </div>
            <p className="text-[10px] text-text-muted print-text-muted border-t border-border/40 pt-1 font-mono">
              {report.cards.health.context} · {report.cards.health.techDetail}
            </p>
          </div>
        </div>

        {/* LAYER 3: Live Prioritized Actions */}
        <div className="rounded-xl border border-border bg-surface p-5 space-y-3.5 print-card">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-2.5">
            <h4 className="text-xs font-bold uppercase tracking-wider text-text-primary print-text-dark flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-brand-perf" />
              Live Engine Recommendations
              {report.maturityTier.level < 4 ? ` (To Reach Level ${nextLevel})` : ' (Maintenance)'}
            </h4>
            <span className="text-[11px] font-mono text-text-muted">
              {report.estimatedTotalGainPts > 0
                ? `Projected gain: +${report.estimatedTotalGainPts.toFixed(1)} points`
                : 'No active penalty triggers'}
            </span>
          </div>

          <div className="space-y-2.5">
            {report.topActions.map((action, idx) => (
              <div
                key={`${action.ruleId || idx}-${idx}`}
                className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-lg border border-border/70 bg-surface-secondary/30 p-3 text-xs print-card"
              >
                <div className="flex items-start gap-2.5">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-slate-800 text-[10px] font-mono font-bold text-text-muted border border-border">
                    {idx + 1}
                  </span>
                  <div>
                    <span className="font-semibold text-text-primary print-text-dark">
                      {action.title}
                    </span>
                    <p className="text-[11px] text-text-muted print-text-muted mt-0.5">
                      {action.description}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-2 shrink-0 self-end sm:self-center">
                  <span className="text-[10px] font-mono text-emerald-400 font-semibold bg-emerald-500/10 border border-emerald-500/20 rounded px-2 py-0.5">
                    {action.expectedImpact}
                  </span>
                  <span
                    className={`rounded px-2 py-0.5 text-[10px] font-bold uppercase font-mono ${
                      action.priority === 'High'
                        ? 'bg-rose-500/15 text-rose-400 border border-rose-500/30'
                        : action.priority === 'Medium'
                        ? 'bg-amber-500/15 text-amber-400 border border-amber-500/30'
                        : 'bg-slate-800 text-text-muted border border-border'
                    }`}
                  >
                    {action.priority}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* ACCORDION: TECHNICAL DETAILS & AUDIT APPENDIX */}
        <div className="print-page-break space-y-4">
          <div className="no-print">
            <button
              type="button"
              onClick={() => setShowTechnicalDetails(!showTechnicalDetails)}
              className="w-full flex items-center justify-between rounded-xl border border-border bg-surface-secondary/40 px-4 py-3 text-xs font-semibold text-text-primary hover:bg-surface-secondary transition-all"
            >
              <span className="flex items-center gap-2">
                {showTechnicalDetails ? (
                  <ChevronDown className="h-4 w-4 text-brand-perf" />
                ) : (
                  <ChevronRight className="h-4 w-4 text-brand-perf" />
                )}
                View Technical Audit Details (SLI/SLO Contract, 5-Comp P-Score, 3-Comp S-Score &amp; MongoDB History)
              </span>
              <span className="text-text-muted font-mono text-[11px]">
                {showTechnicalDetails ? 'Collapse Appendix' : 'Expand Details'}
              </span>
            </button>
          </div>

          {(showTechnicalDetails || typeof window !== 'undefined') && (
            <div className={`space-y-4 ${showTechnicalDetails ? 'block' : 'hidden print:block'}`}>
              {/* Detailed SLI/SLO/SLA Contract Table (Dynamic) */}
              <div className="rounded-xl border border-border bg-surface p-4 space-y-3 print-card">
                <div className="flex items-center justify-between border-b border-border/60 pb-2">
                  <h5 className="text-xs font-bold uppercase tracking-wider text-text-primary print-text-dark">
                    Detailed Service Level Objective (SLO) &amp; SLA Compliance Table
                  </h5>
                  <span className={`text-[10px] font-mono font-semibold ${slaSummaryColor}`}>
                    SLA Status: {compliantCount}/{totalIndicators} Compliant ({compliancePercent}%)
                  </span>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs font-mono">
                    <thead className="bg-surface-secondary/50 text-text-muted border-b border-border/60 uppercase">
                      <tr>
                        <th className="px-3 py-2">Metric</th>
                        <th className="px-3 py-2">SLI (Measured)</th>
                        <th className="px-3 py-2">SLO (Target)</th>
                        <th className="px-3 py-2">SLA (Contract)</th>
                        <th className="px-3 py-2">Compliance</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/40 text-text-secondary print-text-dark">
                      <tr>
                        <td className="px-3 py-2 font-medium text-text-primary print-text-dark">
                          Uptime (HTTP Availability)
                        </td>
                        <td className={`px-3 py-2 font-bold ${availStyle.text}`}>
                          {report.hasTelemetry ? `${report.sliSloSla.availability.sli}%` : '—'}
                        </td>
                        <td className="px-3 py-2">≥ {report.sliSloSla.availability.slo}%</td>
                        <td className="px-3 py-2">≥ {report.sliSloSla.availability.sla}%</td>
                        <td className="px-3 py-2">
                          <span className={`font-bold ${availStyle.text}`}>{availStyle.label}</span>
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-medium text-text-primary print-text-dark">
                          Response Speed (P95)
                        </td>
                        <td className={`px-3 py-2 font-bold ${p95Style.text}`}>
                          {report.hasTelemetry ? `${report.sliSloSla.p95Latency.sli} ms` : '—'}
                        </td>
                        <td className="px-3 py-2">≤ {report.sliSloSla.p95Latency.slo} ms</td>
                        <td className="px-3 py-2">≤ {report.sliSloSla.p95Latency.sla} ms</td>
                        <td className="px-3 py-2">
                          <span className={`font-bold ${p95Style.text}`}>{p95Style.label}</span>
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-medium text-text-primary print-text-dark">
                          Tail Latency (P99)
                        </td>
                        <td className={`px-3 py-2 font-bold ${p99Style.text}`}>
                          {report.hasTelemetry ? `${report.sliSloSla.p99Latency.sli} ms` : '—'}
                        </td>
                        <td className="px-3 py-2">≤ {report.sliSloSla.p99Latency.slo} ms</td>
                        <td className="px-3 py-2">≤ {report.sliSloSla.p99Latency.sla} ms</td>
                        <td className="px-3 py-2">
                          <span className={`font-bold ${p99Style.text}`}>{p99Style.label}</span>
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-medium text-text-primary print-text-dark">
                          HTTP Request Failure Rate
                        </td>
                        <td className={`px-3 py-2 font-bold ${errStyle.text}`}>
                          {report.hasTelemetry ? `${report.sliSloSla.errorRate.sli}%` : '—'}
                        </td>
                        <td className="px-3 py-2">≤ {report.sliSloSla.errorRate.slo}%</td>
                        <td className="px-3 py-2">≤ {report.sliSloSla.errorRate.sla}%</td>
                        <td className="px-3 py-2">
                          <span className={`font-bold ${errStyle.text}`}>{errStyle.label}</span>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              {/* 5-Component P-Score + 3-Component S-Score Breakdown & Tracing */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                <div className="rounded-xl border border-border bg-surface p-4 space-y-2 print-card text-xs font-mono">
                  <div className="flex items-center justify-between">
                    <h5 className="font-bold uppercase tracking-wider text-text-primary print-text-dark">
                      5-Component P-Score (15% OP)
                    </h5>
                    <span className="text-[10px] text-text-muted">
                      AHP CR={report.ahpSummary.pConsistencyRatio.toFixed(4)}
                    </span>
                  </div>
                  <div className="space-y-1.5 pt-1">
                    <div className="flex justify-between border-b border-border/40 pb-1">
                      <span className="text-text-muted print-text-muted">
                        Latency Drift ({(report.weights.drift * 100).toFixed(1)}%):
                      </span>
                      <span className="font-bold text-text-primary print-text-dark">
                        -{report.penalties.driftPenaltyPts.toFixed(2)} pts (pen {report.signals.driftScore.toFixed(3)})
                      </span>
                    </div>
                    <div className="flex justify-between border-b border-border/40 pb-1">
                      <span className="text-text-muted print-text-muted">
                        Fan-Out DAG ({(report.weights.fanout * 100).toFixed(1)}%):
                      </span>
                      <span className="font-bold text-text-primary print-text-dark">
                        -{report.penalties.fanOutPenaltyPts.toFixed(2)} pts (pen {report.signals.fanOutScore.toFixed(3)})
                      </span>
                    </div>
                    <div className="flex justify-between border-b border-border/40 pb-1">
                      <span className="text-text-muted print-text-muted">
                        Throughput ({(report.weights.throughput * 100).toFixed(1)}%):
                      </span>
                      <span className="font-bold text-text-primary print-text-dark">
                        -{report.penalties.throughputPenaltyPts.toFixed(2)} pts (pen {report.signals.throughputScore.toFixed(3)})
                      </span>
                    </div>
                    <div className="flex justify-between border-b border-border/40 pb-1">
                      <span className="text-text-muted print-text-muted">
                        Resource ({(report.weights.resource * 100).toFixed(1)}%):
                      </span>
                      <span className="font-bold text-text-primary print-text-dark">
                        -{report.penalties.resourcePenaltyPts.toFixed(2)} pts (pen {report.signals.resourceScore.toFixed(3)})
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-text-muted print-text-muted">
                        ML Anomaly ({(report.weights.anomaly * 100).toFixed(1)}%):
                      </span>
                      <span className="font-bold text-text-primary print-text-dark">
                        -{report.penalties.anomalyPenaltyPts.toFixed(2)} pts (pen {report.signals.anomalyScore.toFixed(3)})
                      </span>
                    </div>
                  </div>
                </div>

                <div className="rounded-xl border border-border bg-surface p-4 space-y-2 print-card text-xs font-mono">
                  <div className="flex items-center justify-between">
                    <h5 className="font-bold uppercase tracking-wider text-text-primary print-text-dark">
                      Scalability S-Score (20% OP) &amp; Topology
                    </h5>
                    <span className="text-[10px] text-text-muted">
                      AHP CR={report.ahpSummary.sConsistencyRatio.toFixed(4)}
                    </span>
                  </div>
                  <div className="space-y-1.5 pt-1">
                    <div className="flex justify-between border-b border-border/40 pb-1">
                      <span className="text-text-muted print-text-muted">Responsiveness (35%):</span>
                      <span className="font-bold text-text-primary print-text-dark">
                        -{report.scalability.penalties.responsivenessPenaltyPts.toFixed(1)} pts ({report.scalability.signals.responsivenessLevel})
                      </span>
                    </div>
                    <div className="flex justify-between border-b border-border/40 pb-1">
                      <span className="text-text-muted print-text-muted">Elasticity (30%):</span>
                      <span className="font-bold text-text-primary print-text-dark">
                        -{report.scalability.penalties.elasticityPenaltyPts.toFixed(1)} pts ({report.scalability.podReplicaCount} rep · {report.scalability.signals.elasticityLevel})
                      </span>
                    </div>
                    <div className="flex justify-between border-b border-border/40 pb-1">
                      <span className="text-text-muted print-text-muted">Stability (35%):</span>
                      <span className="font-bold text-text-primary print-text-dark">
                        -{report.scalability.penalties.stabilityPenaltyPts.toFixed(1)} pts ({report.scalability.signals.stabilityLevel})
                      </span>
                    </div>
                    <div className="flex justify-between border-b border-border/40 pb-1">
                      <span className="text-text-muted print-text-muted">Fan-Out / Depth:</span>
                      <span className="font-bold text-text-primary print-text-dark">
                        {report.tracing.directFanOutCount} svc · Depth {report.tracing.maxDependencyDepth} ({report.tracing.executionPattern})
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-text-muted print-text-muted">Primary Bottleneck:</span>
                      <span className="font-bold text-text-primary print-text-dark text-right truncate max-w-[60%]">
                        {report.tracing.primaryBottleneck}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              {/* Historical MongoDB Track Record for this service */}
              <div className="rounded-xl border border-border bg-surface p-4 space-y-2.5 print-card">
                <div className="flex items-center justify-between border-b border-border/60 pb-2">
                  <h5 className="text-xs font-bold uppercase tracking-wider text-text-primary print-text-dark flex items-center gap-1.5">
                    <Database className="h-3.5 w-3.5 text-brand-perf" />
                    MongoDB Historical Audit Track Record ({report.serviceId})
                  </h5>
                  <span className="text-[10px] font-mono text-text-muted">
                    {dbHistory.length} Recorded Checkpoints
                  </span>
                </div>

                {isLoadingHistory ? (
                  <p className="text-xs text-text-muted font-mono py-2">Loading checkpoints from MongoDB...</p>
                ) : dbHistory.length === 0 ? (
                  <p className="text-xs text-text-muted py-2">
                    No prior records in MongoDB. Click &ldquo;Save to DB&rdquo; above to record this evaluation.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs font-mono">
                      <thead className="bg-surface-secondary/40 text-text-muted border-b border-border/60 uppercase">
                        <tr>
                          <th className="px-2.5 py-1.5">Timestamp</th>
                          <th className="px-2.5 py-1.5">P-Score</th>
                          <th className="px-2.5 py-1.5">S-Score</th>
                          <th className="px-2.5 py-1.5">Speed (P95)</th>
                          <th className="px-2.5 py-1.5">Uptime</th>
                          <th className="px-2.5 py-1.5">Gate</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border/40 text-text-secondary print-text-dark">
                        {dbHistory.slice(0, 5).map((item, idx) => {
                          const rowP = Number(item.overallPScore ?? item.pScore);
                          const rowS = Number(item.overallSScore ?? item.scalability?.sScore);
                          const rowP95 = item.sliSloSla?.p95Latency?.sli;
                          const rowAvail = item.sliSloSla?.availability?.sli;
                          const rowGate = getHistoryGateStyle(
                            item.sliSloSla?.errorBudget?.releaseRecommendation
                          );
                          return (
                            <tr key={item._id || idx}>
                              <td className="px-2.5 py-1.5 text-text-muted">
                                {item.evaluatedAt ||
                                  (item.timestampMs
                                    ? new Date(item.timestampMs).toISOString().replace('T', ' ').slice(0, 19)
                                    : '—')}
                              </td>
                              <td className="px-2.5 py-1.5 font-bold text-text-primary print-text-dark">
                                {Number.isFinite(rowP) ? `${rowP.toFixed(1)}/100` : '—'}
                              </td>
                              <td className="px-2.5 py-1.5 font-bold text-text-primary print-text-dark">
                                {Number.isFinite(rowS) ? `${rowS.toFixed(1)}/100` : '—'}
                              </td>
                              <td className="px-2.5 py-1.5">
                                {rowP95 !== undefined && rowP95 !== null ? `${rowP95} ms` : '—'}
                              </td>
                              <td className="px-2.5 py-1.5">
                                {rowAvail !== undefined && rowAvail !== null ? `${rowAvail}%` : '—'}
                              </td>
                              <td className="px-2.5 py-1.5">
                                <span className={`font-bold ${rowGate.text}`}>{rowGate.label}</span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Professional Footer */}
        <div className="flex flex-wrap items-center justify-between text-[11px] text-text-muted border-t border-border/60 pt-3.5 print:border-slate-300">
          <span>
            Operational Performance Engine (5P + 3S) • SLIIT Research Project J26-SE-308
          </span>
          <span className="font-mono text-[10px]">
            Data sources: Prometheus · Jaeger Tracing · Docker/K8s · MongoDB
          </span>
        </div>
      </div>
    </div>
  );
};
