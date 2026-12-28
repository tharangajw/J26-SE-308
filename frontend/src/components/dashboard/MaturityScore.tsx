import React, { useEffect, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import { RefreshCw } from 'lucide-react';
import { Card, CardContent } from '../ui/Card';
import { mockAssessmentData } from '../../data/mockData';
import { useTelemetry } from '../../context/TelemetryContext';
import {
  useLivePerformance,
  type LivePerformanceState,
} from '../../hooks/useLivePerformance';

interface MaturityScoreProps {
  performance?: LivePerformanceState;
}

export const MaturityScore: React.FC<MaturityScoreProps> = ({ performance }) => {
  const { oScore, telemetry } = useTelemetry();
  const fallbackPerf = useLivePerformance(!performance);
  const perf = performance ?? fallbackPerf;
  const [score, setScore] = useState(0);
  const displayedScoreRef = useRef(0);

  const livePerfDimScore =
    perf.hasLiveData && perf.opScore !== null
      ? perf.opScore
      : mockAssessmentData.dimensions.performance.score;
  const liveObsDimScore = telemetry
    ? Number(oScore.toFixed(1))
    : mockAssessmentData.dimensions.observability.score;

  // Recompute overall score incorporating live Performance (OP = P 15% + S 20%) & live O-Score when available
  const targetScore =
    perf.hasLiveData || telemetry
      ? Number(
          (
            (mockAssessmentData.dimensions.cicd.score +
              livePerfDimScore +
              liveObsDimScore +
              mockAssessmentData.dimensions.faultTolerance.score) /
            4
          ).toFixed(1)
        )
      : mockAssessmentData.overallScore;

  useEffect(() => {
    let rafId = 0;
    let startTime = 0;
    const fromScore = displayedScoreRef.current;
    const duration = fromScore === 0 ? 1200 : 600;

    const animate = (time: number) => {
      if (!startTime) startTime = time;
      const progress = Math.min(1, (time - startTime) / duration);
      const easeProgress = 1 - Math.pow(1 - progress, 4);
      const next = fromScore + (targetScore - fromScore) * easeProgress;
      displayedScoreRef.current = next;
      setScore(next);

      if (progress < 1) {
        rafId = requestAnimationFrame(animate);
      }
    };

    rafId = requestAnimationFrame(animate);
    return () => cancelAnimationFrame(rafId);
  }, [targetScore]);

  return (
    <Card className="h-full bg-surface-secondary/30 flex flex-col justify-center">
      <CardContent className="p-8 flex items-center gap-10">
        <div className="relative w-48 h-48 flex-shrink-0">
          <svg viewBox="0 0 100 100" className="w-full h-full -rotate-90 transform">
            {/* Background Track */}
            <circle
              cx="50"
              cy="50"
              r="45"
              fill="none"
              stroke="var(--color-border)"
              strokeWidth="4"
            />
            {/* Animated Score Arc */}
            <motion.circle
              cx="50"
              cy="50"
              r="45"
              fill="none"
              stroke="var(--color-text-primary)"
              strokeWidth="4"
              strokeLinecap="round"
              strokeDasharray="283"
              initial={{ strokeDashoffset: 283 }}
              animate={{ strokeDashoffset: 283 - (283 * score) / 100 }}
              transition={{ duration: 1.2, ease: 'easeOut' }}
            />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-4xl font-semibold font-mono tracking-tighter">
              {score.toFixed(1)}
            </span>
            <span className="text-xs uppercase tracking-widest text-text-secondary mt-1 font-medium">
              {targetScore >= 85
                ? 'Level 4: Optimized'
                : targetScore >= 70
                ? 'Level 3: Resilient'
                : mockAssessmentData.overallLevel}
            </span>
          </div>
        </div>

        <div className="flex flex-col space-y-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-xl font-medium">Architecture Maturity</h3>
              {perf.hasLiveData && perf.pScore !== null && (
                <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-400">
                  Live P-Score: {perf.pScore.toFixed(1)}
                </span>
              )}
              {perf.hasLiveData && perf.sScore !== null && (
                <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-400">
                  Live S-Score: {perf.sScore.toFixed(1)}
                </span>
              )}
              {telemetry && (
                <span className="rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2 py-0.5 font-mono text-[10px] text-cyan-400">
                  Live O-Score: {oScore.toFixed(1)}
                </span>
              )}
              <button
                type="button"
                onClick={() => perf.refresh(true)}
                disabled={perf.isRefreshing}
                title="Refresh live Performance & Scalability scores now"
                className="inline-flex items-center gap-1 rounded-full border border-border bg-surface px-2 py-0.5 font-mono text-[10px] text-text-secondary hover:text-text-primary transition-colors disabled:opacity-50"
              >
                <RefreshCw className={`h-2.5 w-2.5 ${perf.isRefreshing ? 'animate-spin' : ''}`} />
                {perf.lastUpdated ? perf.lastUpdated.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : 'Sync'}
              </button>
            </div>
            <p className="text-sm text-text-secondary mt-1 max-w-sm leading-relaxed">
              Overall engineering maturity incorporates real-time Performance (P-Score), Scalability (S-Score), and Observability telemetry from active microservices.
            </p>
          </div>

          <div className="flex gap-8">
            <div className="flex flex-col">
              <span className="text-xs text-text-muted mb-1">Previous Score</span>
              <span className="font-mono text-sm">{mockAssessmentData.previousScore.toFixed(1)}</span>
            </div>
            <div className="flex flex-col">
              <span className="text-xs text-text-muted mb-1">Baseline Trend</span>
              <span className="font-mono text-sm text-brand-obs">
                {targetScore - mockAssessmentData.previousScore >= 0 ? '+' : ''}
                {(targetScore - mockAssessmentData.previousScore).toFixed(1)}%
              </span>
            </div>
            <div className="flex flex-col">
              <span className="text-xs text-text-muted mb-1">AHP Consistency</span>
              <span className="font-mono text-sm text-emerald-400">CR &lt; 0.10</span>
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  );
};
