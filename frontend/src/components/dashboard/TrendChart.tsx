import React from 'react';
import { Card, CardHeader, CardTitle, CardContent } from '../ui/Card';
import { mockAssessmentData } from '../../data/mockData';
import { useTelemetry } from '../../context/TelemetryContext';
import {
  useLivePerformance,
  type LivePerformanceState,
} from '../../hooks/useLivePerformance';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';

interface TrendChartProps {
  performance?: LivePerformanceState;
}

interface TrendPoint {
  date: string;
  overall: number;
  cicd?: number;
  performance?: number;
  scalability?: number;
  observability?: number;
  faultTolerance?: number;
}

export const TrendChart: React.FC<TrendChartProps> = ({ performance }) => {
  const { history, oScore } = useTelemetry();
  const fallbackPerf = useLivePerformance(!performance);
  const perf = performance ?? fallbackPerf;
  const pHistory = perf.data?.pScoreHistory ?? [];

  const data: TrendPoint[] = (() => {
    if (pHistory.length > 0) {
      const recentPerf = pHistory.slice(-20);
      const recentObs = history.slice(-recentPerf.length);
      return recentPerf.map((pt, idx) => {
        const obsRecord = recentObs[idx];
        const obsVal = obsRecord ? obsRecord.oscore : oScore > 0 ? Number(oScore.toFixed(1)) : undefined;
        const perfVal = Number((pt.overallPScore ?? 0).toFixed(1));
        const scaleVal =
          pt.overallSScore != null ? Number(pt.overallSScore.toFixed(1)) : undefined;
        const opVal =
          pt.overallOpScore != null
            ? Number(pt.overallOpScore.toFixed(1))
            : scaleVal != null
            ? Number(((perfVal * 15 + scaleVal * 20) / 35).toFixed(1))
            : perfVal;
        const label =
          pt.timeSlot?.slice(0, 5) ||
          (pt.timestampMs
            ? new Date(pt.timestampMs).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
            : `#${idx + 1}`);
        const overall =
          obsVal !== undefined
            ? Number(
                (
                  (mockAssessmentData.dimensions.cicd.score +
                    opVal +
                    obsVal +
                    mockAssessmentData.dimensions.faultTolerance.score) /
                  4
                ).toFixed(1)
              )
            : opVal;
        return {
          date: label,
          overall,
          performance: perfVal,
          scalability: scaleVal,
          observability: obsVal,
        };
      });
    }

    if (history.length > 0) {
      const livePerfVal = perf.hasLiveData ? perf.pScore ?? undefined : undefined;
      const liveScaleVal = perf.hasLiveData ? perf.sScore ?? undefined : undefined;
      return history.map((record) => ({
        date: new Date(record.date).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        overall: record.oscore,
        performance: livePerfVal,
        scalability: liveScaleVal,
        observability: record.oscore,
      }));
    }

    return mockAssessmentData.history;
  })();

  return (
    <Card className="h-full flex flex-col">
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-sm uppercase tracking-wider text-text-secondary">Assessment History</CardTitle>
          <div className="flex items-center gap-3 font-mono text-[10px] text-text-muted">
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-brand-perf" /> P-Score
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-sky-400" /> S-Score
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-brand-obs" /> O-Score
            </span>
          </div>
        </div>
      </CardHeader>
      <CardContent className="flex-1 min-h-[300px]">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 5, right: 20, bottom: 5, left: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" vertical={false} />
            <XAxis 
              dataKey="date" 
              tick={{ fill: 'var(--color-text-secondary)', fontSize: 12, fontFamily: 'var(--font-mono)' }} 
              axisLine={false} 
              tickLine={false} 
              dy={10}
            />
            <YAxis 
              domain={[0, 100]} 
              tick={{ fill: 'var(--color-text-secondary)', fontSize: 12, fontFamily: 'var(--font-mono)' }} 
              axisLine={false} 
              tickLine={false} 
              dx={-10}
            />
            <Tooltip 
              contentStyle={{ backgroundColor: 'var(--color-surface)', borderColor: 'var(--color-border)', borderRadius: '6px' }}
              itemStyle={{ fontFamily: 'var(--font-mono)', fontSize: 13 }}
            />
            <Line type="monotone" dataKey="overall" name="Overall" stroke="var(--color-text-primary)" strokeWidth={2} dot={{ r: 3, fill: 'var(--color-background)', strokeWidth: 2 }} activeDot={{ r: 5 }} />
            <Line type="monotone" dataKey="cicd" name="CI/CD" stroke="var(--color-brand-cicd)" strokeWidth={1} strokeOpacity={0.5} dot={false} />
            <Line type="monotone" dataKey="performance" name="P-Score" stroke="var(--color-brand-perf)" strokeWidth={2} dot={false} connectNulls />
            <Line type="monotone" dataKey="scalability" name="S-Score" stroke="#38BDF8" strokeWidth={1.75} dot={false} connectNulls />
            <Line type="monotone" dataKey="observability" name="O-Score" stroke="var(--color-brand-obs)" strokeWidth={1.5} strokeOpacity={0.8} dot={false} connectNulls />
            <Line type="monotone" dataKey="faultTolerance" name="Resilience" stroke="var(--color-brand-fault)" strokeWidth={1} strokeOpacity={0.5} dot={false} />
          </LineChart>
        </ResponsiveContainer>
      </CardContent>
    </Card>
  );
};
