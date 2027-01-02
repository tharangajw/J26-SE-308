import React from 'react';
import { Card, CardHeader, CardTitle, CardContent } from '../ui/Card';
import { mockAssessmentData } from '../../data/mockData';
import { useTelemetry } from '../../context/TelemetryContext';
import {
  useLivePerformance,
  type LivePerformanceState,
} from '../../hooks/useLivePerformance';
import { Radar, RadarChart, PolarGrid, PolarAngleAxis, PolarRadiusAxis, ResponsiveContainer, Tooltip } from 'recharts';

interface MaturityProfileProps {
  performance?: LivePerformanceState;
}

export const MaturityProfile: React.FC<MaturityProfileProps> = ({ performance }) => {
  const { oScore, telemetry } = useTelemetry();
  const fallbackPerf = useLivePerformance(!performance);
  const perf = performance ?? fallbackPerf;

  const perfScore =
    perf.hasLiveData && perf.opScore !== null
      ? perf.opScore
      : mockAssessmentData.dimensions.performance.score;
  const obsScore = telemetry
    ? Number(oScore.toFixed(1))
    : mockAssessmentData.dimensions.observability.score;

  const data = [
    {
      subject: 'CI/CD',
      A: mockAssessmentData.dimensions.cicd.score,
      fullMark: 100,
    },
    {
      subject: 'Performance',
      A: perfScore,
      fullMark: 100,
    },
    {
      subject: 'Fault Tolerance',
      A: mockAssessmentData.dimensions.faultTolerance.score,
      fullMark: 100,
    },
    {
      subject: 'Observability',
      A: obsScore,
      fullMark: 100,
    },
  ];

  return (
    <Card className="h-full flex flex-col">
      <CardHeader>
        <div className="flex items-center justify-between">
          <CardTitle className="text-sm uppercase tracking-wider text-text-secondary">Maturity Profile</CardTitle>
          {perf.hasLiveData && (
            <span className="font-mono text-[10px] text-brand-perf">
              Perf: {perfScore.toFixed(1)}
            </span>
          )}
        </div>
      </CardHeader>
      <CardContent className="flex-1 min-h-[300px]">
        <ResponsiveContainer width="100%" height="100%">
          <RadarChart cx="50%" cy="50%" outerRadius="70%" data={data}>
            <PolarGrid stroke="var(--color-border)" />
            <PolarAngleAxis 
              dataKey="subject" 
              tick={{ fill: 'var(--color-text-secondary)', fontSize: 12, fontFamily: 'var(--font-mono)' }} 
            />
            <PolarRadiusAxis angle={90} domain={[0, 100]} tick={false} axisLine={false} />
            <Tooltip 
              contentStyle={{ backgroundColor: 'var(--color-surface)', borderColor: 'var(--color-border)', borderRadius: '6px' }}
              itemStyle={{ color: 'var(--color-text-primary)' }}
            />
            <Radar
              name="Score"
              dataKey="A"
              stroke="var(--color-text-primary)"
              fill="var(--color-text-primary)"
              fillOpacity={0.1}
              strokeWidth={2}
            />
          </RadarChart>
        </ResponsiveContainer>
      </CardContent>
    </Card>
  );
};
