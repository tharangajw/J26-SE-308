import React from 'react';
import { CheckCircle2, AlertTriangle, XCircle, ChevronDown, X, ArrowRight } from 'lucide-react';
import { Card, CardHeader, CardTitle, CardContent } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { ProgressBar } from '../ui/ProgressBar';

export interface CicdRunRecord {
  id: string;
  prNumber: number;
  title: string;
  service: string;
  phase1: {
    commitFreq: number;
    coDeployRate: number;
    couplingIndex: number;
  };
  phase2: {
    apiChanges: number;
    downstreamCount: number;
    blastRadius: number;
  };
  phase3: {
    podRestarts: number;
    cpuSpikePct: number;
    memSpikePct?: number;
    errorRatePct: number;
    maxCallDepth: number;
    syncCallCount: number;
  };
  cscore: number | null;
  mlCscore?: number | null;
  mlDecision?: string | null;
  governanceOverrides?: string[];
  decision?: string;
  status: 'Passed' | 'Blocked' | 'Incomplete';
  time: string;
}

export function normalizeDecision(run: { decision?: string; status?: string }): 'LOW_RISK' | 'HIGH_RISK' | 'INCOMPLETE' {
  const dec = (run.decision || '').toUpperCase();
  if (dec === 'LOW_RISK') return 'LOW_RISK';
  if (dec === 'HIGH_RISK') return 'HIGH_RISK';
  if (dec === 'INCOMPLETE') return 'INCOMPLETE';
  if (run.status === 'Passed') return 'LOW_RISK';
  return 'HIGH_RISK';
}

export function getPlainReasonAndAction(run: CicdRunRecord, threshold: number | null): {
  reason: string;
  nextAction: string;
  githubCheck: string;
} {
  const dec = normalizeDecision(run);
  if (dec === 'INCOMPLETE') {
    return {
      reason: 'Required architectural, API contract, or runtime test evidence was missing or unverified.',
      nextAction: 'Open the Phase 1–3 tabs above to inspect missing evidence, then re-run the PR check.',
      githubCheck: 'failure (Blocked — required evidence is missing)',
    };
  }
  if (dec === 'LOW_RISK') {
    return {
      reason: 'No breaking API impact or runtime failures were detected, and overall risk is within the safe gate.',
      nextAction: 'Safe to proceed with code review and merge.',
      githubCheck: 'success (Passed)',
    };
  }

  const drivers: string[] = [];
  if (run.phase2.blastRadius > 0) {
    drivers.push(`${run.phase2.apiChanges} breaking API change(s) affecting ${run.phase2.downstreamCount} downstream service(s)`);
  }
  if (run.phase3.podRestarts >= 2) {
    drivers.push(`${run.phase3.podRestarts} container restart(s) during runtime test`);
  }
  if (run.phase3.errorRatePct > 5) {
    drivers.push(`${run.phase3.errorRatePct}% runtime error rate`);
  }
  if (run.phase3.maxCallDepth > 3 || run.phase3.syncCallCount > 4) {
    drivers.push(`deep or chatty service calls (depth ${run.phase3.maxCallDepth}, sync calls ${run.phase3.syncCallCount})`);
  }
  if (run.phase1.couplingIndex > 0.5) {
    drivers.push(`high historical co-change coupling (${run.phase1.couplingIndex})`);
  }
  const thresholdNote = threshold !== null ? `above the ${threshold}% gate` : 'above the backend risk gate';
  const reason = drivers.length > 0
    ? `Blocked due to ${drivers.join('; ')}.`
    : `Combined 10-feature risk score (${run.cscore ?? 'N/A'}%) is ${thresholdNote}.`;

  return {
    reason,
    nextAction: run.phase2.blastRadius > 0
      ? 'Review breaking API changes with downstream service owners before merging.'
      : 'Inspect runtime health and recent changes in the Phase tabs, resolve failures, and push a new commit.',
    githubCheck: 'failure (Blocked)',
  };
}

interface PrDetailPanelProps {
  run: CicdRunRecord;
  threshold: number | null;
  onClose: () => void;
  onOpenPhaseTab: (tab: 'phase1' | 'phase2' | 'phase3') => void;
}

export const PrDetailPanel: React.FC<PrDetailPanelProps> = ({
  run,
  threshold,
  onClose,
  onOpenPhaseTab,
}) => {
  const dec = normalizeDecision(run);
  const { reason, nextAction, githubCheck } = getPlainReasonAndAction(run, threshold);

  const badgeVariant = dec === 'LOW_RISK' ? 'success' : dec === 'INCOMPLETE' ? 'warning' : 'destructive';
  const badgeLabel = dec === 'LOW_RISK' ? 'Low Risk — Safe to Merge' : dec === 'INCOMPLETE' ? 'Incomplete — Needs Evidence' : 'High Risk — Merge Blocked';

  return (
    <Card className="border-brand-cicd/40 bg-surface">
      <CardHeader className="pb-3 flex flex-row items-start justify-between gap-4 border-b border-border/60">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="text-base">
              {run.id} — <span className="font-mono text-brand-cicd">{run.service}</span>
            </CardTitle>
            <Badge variant={badgeVariant}>{badgeLabel}</Badge>
          </div>
          <p className="text-xs text-text-secondary">{reason}</p>
        </div>
        <button
          onClick={onClose}
          className="p-1.5 rounded-lg text-text-muted hover:text-text-primary hover:bg-surface-secondary transition-colors"
          aria-label="Close PR details"
        >
          <X className="w-4 h-4" />
        </button>
      </CardHeader>

      <CardContent className="pt-4 space-y-4">
        {/* Governance & Decision Distinction */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="p-3 rounded-lg bg-surface-secondary/50 border border-border/60 space-y-1.5">
            <div className="text-[11px] text-text-muted uppercase tracking-wider">Final C-Score Decision</div>
            <div className="flex items-baseline justify-between">
              <span className="text-xl font-bold font-mono text-text-primary">
                {run.cscore !== null ? `${run.cscore.toFixed(1)}%` : 'N/A (Model Not Scored)'}
              </span>
              <span className="text-[11px] font-mono text-text-muted">
                {threshold !== null ? `Gate: <= ${threshold}%` : 'Backend threshold'}
              </span>
            </div>
            {(run.mlCscore !== undefined || (run.governanceOverrides && run.governanceOverrides.length > 0)) && (
              <div className="text-[11px] text-text-secondary font-mono">
                ML Score: {run.mlCscore !== null && run.mlCscore !== undefined ? `${run.mlCscore.toFixed(1)}%` : 'Not Scored'}
                {run.governanceOverrides && run.governanceOverrides.length > 0
                  ? ` • Governance: ${run.governanceOverrides.join(', ')}`
                  : ''}
              </div>
            )}
            {run.cscore !== null && (
              <ProgressBar
                value={run.cscore}
                indicatorColor={dec === 'LOW_RISK' ? 'bg-emerald-500' : dec === 'INCOMPLETE' ? 'bg-amber-500' : 'bg-rose-500'}
              />
            )}
          </div>

          <div className="p-3 rounded-lg bg-surface-secondary/50 border border-border/60 space-y-1">
            <div className="text-[11px] text-text-muted uppercase tracking-wider">GitHub Check Conclusion</div>
            <div className="text-xs font-mono font-semibold text-text-primary">{githubCheck}</div>
            <div className="text-[11px] text-text-secondary">Evaluated at {run.time}</div>
          </div>

          <div className="p-3 rounded-lg bg-surface-secondary/50 border border-border/60 space-y-1">
            <div className="text-[11px] text-text-muted uppercase tracking-wider">Recommended Next Action</div>
            <div className="text-xs text-text-primary leading-relaxed">{nextAction}</div>
          </div>
        </div>

        {/* 3 Plain-Language Checks */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <button
            type="button"
            onClick={() => onOpenPhaseTab('phase1')}
            className="text-left p-3 rounded-lg bg-background/60 border border-border/60 hover:border-blue-500/40 transition-colors space-y-1"
          >
            <div className="flex items-center justify-between text-xs font-semibold text-blue-400">
              <span>1. Code Change History</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </div>
            <div className="text-xs text-text-secondary">
              {run.phase1.couplingIndex > 0.5
                ? `High co-change coupling (${run.phase1.couplingIndex})`
                : `Normal coupling (${run.phase1.couplingIndex})`}
            </div>
          </button>

          <button
            type="button"
            onClick={() => onOpenPhaseTab('phase2')}
            className="text-left p-3 rounded-lg bg-background/60 border border-border/60 hover:border-purple-500/40 transition-colors space-y-1"
          >
            <div className="flex items-center justify-between text-xs font-semibold text-purple-400">
              <span>2. API &amp; Dependencies</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </div>
            <div className="text-xs text-text-secondary">
              {run.phase2.blastRadius > 0
                ? `${run.phase2.apiChanges} breaking change(s) × ${run.phase2.downstreamCount} consumer(s)`
                : `${run.phase2.apiChanges} breaking changes, ${run.phase2.downstreamCount} consumers`}
            </div>
          </button>

          <button
            type="button"
            onClick={() => onOpenPhaseTab('phase3')}
            className="text-left p-3 rounded-lg bg-background/60 border border-border/60 hover:border-amber-500/40 transition-colors space-y-1"
          >
            <div className="flex items-center justify-between text-xs font-semibold text-amber-400">
              <span>3. Runtime Test Health</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </div>
            <div className="text-xs text-text-secondary flex items-center gap-1.5">
              {run.phase3.podRestarts > 0 || run.phase3.errorRatePct > 5 ? (
                <XCircle className="w-3.5 h-3.5 text-rose-400 shrink-0" />
              ) : dec === 'INCOMPLETE' ? (
                <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0" />
              ) : (
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
              )}
              <span>
                {dec === 'INCOMPLETE' && run.cscore === null
                  ? 'Runtime evidence incomplete / unverified'
                  : `${run.phase3.podRestarts} restarts • ${run.phase3.errorRatePct}% errors`}
              </span>
            </div>
          </button>
        </div>

        {/* Expandable Technical Details */}
        <details className="rounded-lg border border-border/60 bg-background/40 p-3 text-xs">
          <summary className="cursor-pointer font-semibold text-text-secondary hover:text-text-primary flex items-center gap-2 select-none">
            <ChevronDown className="w-4 h-4" />
            Technical Details (10-Feature Vector &amp; Telemetry)
          </summary>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 mt-3 font-mono text-[11px]">
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">commit_freq</span>{run.phase1.commitFreq}</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">co_deploy_rate</span>{run.phase1.coDeployRate}%</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">api_changes</span>{run.phase2.apiChanges}</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">downstream_count</span>{run.phase2.downstreamCount}</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">blast_radius</span>{run.phase2.blastRadius}</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">max_call_depth</span>{run.phase3.maxCallDepth}</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">sync_call_count</span>{run.phase3.syncCallCount}</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">error_rate_pct</span>{run.phase3.errorRatePct}%</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">pod_restarts</span>{run.phase3.podRestarts}</div>
            <div className="p-2 rounded bg-surface-secondary/60"><span className="text-text-muted block">cpu / mem (info)</span>{run.phase3.cpuSpikePct}% / {run.phase3.memSpikePct ?? 0}%</div>
          </div>
        </details>
      </CardContent>
    </Card>
  );
};
