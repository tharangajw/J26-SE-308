import React from 'react';
import { Card, CardHeader, CardTitle, CardContent } from '../ui/Card';
import { ProgressBar } from '../ui/ProgressBar';
import { mockAssessmentData } from '../../data/mockData';
import { useTelemetry } from '../../context/TelemetryContext';
import {
  useLivePerformance,
  type LivePerformanceState,
} from '../../hooks/useLivePerformance';

interface ScoreBreakdownProps {
  performance?: LivePerformanceState;
}

export const ScoreBreakdown: React.FC<ScoreBreakdownProps> = ({ performance }) => {
  const { oScore, telemetry } = useTelemetry();
  const fallbackPerf = useLivePerformance(!performance);
  const perf = performance ?? fallbackPerf;

  useEffect(() => {
    let mounted = true;
    let requestInFlight = false;
    const fetchLiveFaultTolerance = async () => {
      if (requestInFlight) return;
      requestInFlight = true;
      try {
        const res = await fetch('http://localhost:3010/api/resilience/score');
        if (!res.ok) return;
        const data = await res.json();
        const score = data?.metrics?.score;
        if (mounted && typeof score === 'number' && Number.isFinite(score)) {
          setLiveFaultScore(Number(score.toFixed(1)));
          setLiveFaultLevel(data.metrics.maturity || (score >= 87.5 ? 'Optimized' : score >= 75 ? 'Mature' : score >= 50 ? 'Developing' : 'Initial'));
        }
      } catch {
        // Keep the assessment score visible if the resilience service is unavailable.
      } finally {
        requestInFlight = false;
      }
    };
    fetchLiveFaultTolerance();
    const timer = setInterval(fetchLiveFaultTolerance, 5000);
    return () => {
      mounted = false;
      clearInterval(timer);
    };
  }, []);

  const dims = Object.values(mockAssessmentData.dimensions).map((d) => {
    if (d.id === 'observability' && telemetry) {
      return {
        ...d,
        score: Number(oScore.toFixed(1)),
        level: oScore >= 80 ? 'Proactive' : oScore >= 50 ? 'Intermediate' : 'Reactive',
      };
    }
    if (d.id === 'performance' && perf.hasLiveData && perf.opScore !== null) {
      return {
        ...d,
        score: perf.opScore,
        level: perf.tierLabel || d.level,
      };
    }
    if (d.id === 'faultTolerance' && liveFaultScore !== null) {
      return { ...d, score: liveFaultScore, level: liveFaultLevel || d.level };
    }
    return d;
  });

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-sm uppercase tracking-wider text-text-secondary">
            Dimension Breakdown
          </CardTitle>
          {(telemetry || perf.hasLiveData) && (
            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-400">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
              Live Telemetry
            </span>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-6">
        {dims.map((dim) => {
          let indicatorColor = '';
          if (dim.id === 'cicd') indicatorColor = 'bg-brand-cicd';
          if (dim.id === 'performance') indicatorColor = 'bg-brand-perf';
          if (dim.id === 'observability') indicatorColor = 'bg-brand-obs';
          if (dim.id === 'faultTolerance') indicatorColor = 'bg-brand-fault';

          return (
            <div key={dim.id} className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-sm font-medium">{dim.name}</span>
                  {dim.id === 'performance' && perf.hasLiveData && (
                    <>
                      <span className="rounded bg-brand-perf/15 border border-brand-perf/30 px-1.5 py-0.2 font-mono text-[9px] text-brand-perf">
                        LIVE 1M
                      </span>
                      {perf.pScore !== null && perf.sScore !== null && (
                        <span className="font-mono text-[10px] text-text-muted">
                          P {perf.pScore.toFixed(1)} · S {perf.sScore.toFixed(1)}
                        </span>
                      )}
                    </>
                  )}
                  {dim.id === 'observability' && telemetry && (
                    <span className="rounded bg-brand-obs/15 border border-brand-obs/30 px-1.5 py-0.2 font-mono text-[9px] text-brand-obs">REALTIME</span>
                  )}
                  {dim.id === 'faultTolerance' && liveFaultScore !== null && (
                    <span className="rounded bg-brand-fault/15 border border-brand-fault/30 px-1.5 py-0.2 font-mono text-[9px] text-brand-fault">LIVE R-SCORE</span>
                  )}
                </div>
                <div className="flex items-center gap-3 shrink-0">
                  <span className="text-xs text-text-muted hidden md:inline-block">{dim.level}</span>
                  <span className="text-sm font-mono">{dim.score.toFixed(1)}</span>
                </div>
              </div>
              <ProgressBar value={dim.score} indicatorColor={indicatorColor} />
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
};
