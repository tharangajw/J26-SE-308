import React from 'react';
import { PageContainer } from '../components/layout/PageContainer';
import { MaturityScore } from '../components/dashboard/MaturityScore';
import { MaturityProfile } from '../components/dashboard/MaturityProfile';
import { ScoreBreakdown } from '../components/dashboard/ScoreBreakdown';
import { TrendChart } from '../components/dashboard/TrendChart';
import { RecommendationPanel } from '../components/dashboard/RecommendationPanel';
import { useLivePerformance } from '../hooks/useLivePerformance';

export const Overview: React.FC = () => {
  const performance = useLivePerformance(true);

  return (
    <PageContainer className="space-y-6">
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2">
          <MaturityScore performance={performance} />
        </div>
        <div className="lg:col-span-1">
          <ScoreBreakdown performance={performance} />
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <MaturityProfile performance={performance} />
        <TrendChart performance={performance} />
      </div>

      <div className="grid grid-cols-1 gap-6">
        <RecommendationPanel performance={performance} />
      </div>
    </PageContainer>
  );
};
