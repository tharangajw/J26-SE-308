import { useCallback, useEffect, useState } from 'react';
import { TelemetryService } from '../services/telemetry';

export interface LivePScoreHistoryPoint {
  timestampMs?: number;
  timestamp?: number;
  timeSlot?: string;
  overallPScore: number;
  overallSScore?: number;
  overallOpScore?: number;
  driftHealthScore?: number;
  fanOutHealthScore?: number;
  throughputHealthScore?: number;
  resourceHealthScore?: number;
  anomalyHealthScore?: number;
  apdexScore?: number;
}

export interface LiveServiceEvaluationSummary {
  serviceId: string;
  hasTelemetry: boolean;
  pScore: number;
  sScore?: number;
  opScore?: number;
}

export interface LiveRecommendationSummary {
  id?: string;
  ruleId: string;
  serviceId: string;
  category?: string;
  title: string;
  impact: string;
  effort: string;
  description: string;
  expectedPScoreImprovement: string;
  expectedSScoreImprovement?: string;
  triggerEvidence: string;
}

export interface LivePerformancePayload {
  evaluatedAt?: number;
  scoreUpdateIntervalSec?: number;
  overallPScore: number;
  overallSScore?: number;
  overallOpScore?: number;
  maturityScore?: number;
  maturityTier?: {
    level: number;
    tier: string;
    shortLabel: string;
    summary: string;
  };
  scalabilityMaturityTier?: {
    level: number;
    tier: string;
    shortLabel: string;
    summary: string;
  };
  opMaturityTier?: {
    level: number;
    tier: string;
    shortLabel: string;
    summary: string;
  };
  pScoreHistory?: LivePScoreHistoryPoint[];
  serviceEvaluations?: LiveServiceEvaluationSummary[];
  recommendations?: LiveRecommendationSummary[];
}

export interface LivePerformanceState {
  data: LivePerformancePayload | null;
  hasLiveData: boolean;
  pScore: number | null;
  sScore: number | null;
  opScore: number | null;
  maturityScore: number | null;
  tierLabel: string | null;
  lastUpdated: Date | null;
  isRefreshing: boolean;
  refresh: (force?: boolean) => Promise<void>;
}

const POLL_INTERVAL_MS = 60_000;

export function useLivePerformance(enabled = true): LivePerformanceState {
  const [data, setData] = useState<LivePerformancePayload | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);

  const fetchLivePerformance = useCallback(async (force = false) => {
    setIsRefreshing(true);
    try {
      const collected = TelemetryService.getCollectedServices();
      const activeFromStore = TelemetryService.getActiveService();
      const services = [...collected];
      if (activeFromStore && !services.includes(activeFromStore)) {
        services.push(activeFromStore);
      }

      const params = new URLSearchParams();
      if (services.length > 0) {
        params.set('services', services.join(','));
      }
      if (force) {
        params.set('force', 'true');
      }
      const qs = params.toString();
      const url = `/api/anomaly/pscore/evaluate${qs ? `?${qs}` : ''}`;

      const res = await fetch(url);
      if (res.ok) {
        const payload: LivePerformancePayload = await res.json();
        if (typeof payload.overallPScore === 'number') {
          setData(payload);
          setLastUpdated(new Date(payload.evaluatedAt || Date.now()));
        }
      }
    } catch {
      // Keep last known snapshot when performance-engine is temporarily unreachable
    } finally {
      setIsRefreshing(false);
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;

    fetchLivePerformance(false);
    const timer = setInterval(() => {
      fetchLivePerformance(false);
    }, POLL_INTERVAL_MS);

    const handleServicesUpdated = () => {
      fetchLivePerformance(true);
    };
    window.addEventListener('pscore-services-updated', handleServicesUpdated);

    return () => {
      clearInterval(timer);
      window.removeEventListener('pscore-services-updated', handleServicesUpdated);
    };
  }, [enabled, fetchLivePerformance]);

  const hasLiveData = Boolean(
    data &&
      ((data.serviceEvaluations || []).some((s) => s.hasTelemetry) ||
        data.overallPScore > 0 ||
        (data.overallSScore ?? 0) > 0)
  );

  const pScore =
    hasLiveData && data && typeof data.overallPScore === 'number'
      ? Number(data.overallPScore.toFixed(1))
      : null;
  const sScore =
    hasLiveData && data && typeof data.overallSScore === 'number'
      ? Number(data.overallSScore.toFixed(1))
      : null;
  const opScore =
    hasLiveData && data
      ? typeof data.overallOpScore === 'number' && data.overallOpScore > 0
        ? Number(data.overallOpScore.toFixed(1))
        : pScore
      : null;
  const maturityScore =
    hasLiveData && data
      ? typeof data.maturityScore === 'number' && data.maturityScore > 0
        ? Number(data.maturityScore.toFixed(1))
        : opScore
      : null;
  const tierLabel =
    hasLiveData && data
      ? data.opMaturityTier?.shortLabel ||
        data.maturityTier?.shortLabel ||
        'Level 4: Optimized'
      : null;

  return {
    data,
    hasLiveData,
    pScore,
    sScore,
    opScore,
    maturityScore,
    tierLabel,
    lastUpdated,
    isRefreshing,
    refresh: fetchLivePerformance,
  };
}
