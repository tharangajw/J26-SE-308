import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
  Zap,
  CheckCircle2,
  XCircle,
  RefreshCw,
  Server,
  GitBranch,
  TrendingUp,
  Sparkles,
  Database,
  Layers,
  ArrowUpRight,
  Scale,
  Play,
  RotateCcw,
  Camera,
  AlertTriangle,
  FileText,
  ChevronDown,
  Calculator,
  Code2,
  Download,
  FileSpreadsheet,
  Sliders,
  Cpu
} from 'lucide-react';
import { PageContainer } from '../components/layout/PageContainer';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/Card';
import { TelemetryService } from '../services/telemetry';
import {
  PerformanceFlowHeader,
  PerformanceStepFooter
} from '../components/performace/PerformanceFlowNav';
import {
  PScoreExecutiveReportModal
} from '../components/performace/PScoreExecutiveReportModal';
import {
  RemediationPatchModal,
  type RemediationRecommendation
} from '../components/performace/RemediationPatchModal';
import {
  TraceWaterfallModal
} from '../components/performace/TraceWaterfallModal';
import {
  ErrorBudgetBurnWidget
} from '../components/performace/ErrorBudgetBurnWidget';
import {
  PerformanceScenarioInjector,
  type PerformanceScenarioId
} from '../components/performace/PerformanceScenarioInjector';
import {
  MultiPillarMaturityCard
} from '../components/performace/MultiPillarMaturityCard';
import { ReportService } from '../services/reportService';
import type { PScoreExecutiveReport } from '../services/reportService';

interface MaturityTierInfo {
  level: number;
  tier: string;
  shortLabel: string;
  summary: string;
}

interface ApdexAndTailInfo {
  tailLatencyRatio: number;
  apdexScore: number;
  apdexRating: 'EXCELLENT' | 'GOOD' | 'FAIR' | 'POOR';
  apdexThresholdMs: number;
}

interface FeatureAttributionsInfo {
  cpuPercent: number;
  memoryPercent: number;
  latencyPercent: number;
  errorPercent: number;
  dominantDriver: string;
}

interface ServiceEvaluation {
  serviceId: string;
  hasTelemetry: boolean;
  pScore: number;
  maturityTier: MaturityTierInfo;
  apdexAndTail?: ApdexAndTailInfo;
  signals: {
    driftScore: number;
    driftLevel: string;
    liveP95LatencyMs: number;
    historicalBaselineMs: number;
    fanOutScore: number;
    fanOutLevel: string;
    directFanOutCount: number;
    maxDependencyDepth: number;
    executionPattern?: 'SINGLE' | 'PARALLEL_CONCURRENT' | 'HYBRID_WATERFALL' | 'SEQUENTIAL_N_PLUS_1';
    sequentialRatio?: number;
    isApiGateway: boolean;
    attenuationFactor: number;
    anomalyScore: number;
    isAnomaly: boolean;
    prefiltered: boolean;
    featureAttributions?: FeatureAttributionsInfo;
  };
  penalties: {
    driftPenaltyPts: number;
    fanOutPenaltyPts: number;
    anomalyPenaltyPts: number;
    totalPenaltyPts: number;
  };
  rawMetrics: {
    cpuUsageMillicores: number;
    memoryUsageMB: number;
    avgResponseTimeMs: number;
    p95LatencyMs: number;
    p99LatencyMs?: number;
    rps: number;
  };
}

interface RecommendationItem {
  id?: string;
  ruleId: string;
  serviceId: string;
  category: 'DATABASE_INDEXING' | 'REDIS_CACHING' | 'CONTAINER_BASE_IMAGE';
  title: string;
  impact: 'HIGH' | 'MEDIUM' | 'LOW';
  effort: 'HIGH' | 'MEDIUM' | 'LOW';
  description: string;
  expectedPScoreImprovement: string;
  projectedServiceDeltaPts?: number;
  projectedClusterDeltaPts?: number;
  triggerEvidence: string;
}

interface AHPValidationInfo {
  weights: {
    drift: number;
    fanout: number;
    anomaly: number;
  };
  normalizedWeights?: {
    drift: number;
    fanout: number;
    anomaly: number;
  };
  pairwiseMatrix: number[][];
  labels: string[];
  lambdaMax: number;
  consistencyIndex: number;
  consistencyIndexCI?: number;
  randomIndex: number;
  randomIndexRI?: number;
  consistencyRatio: number;
  consistencyRatioCR?: number;
  isConsistent: boolean;
}

interface PScoreHistoryPoint {
  timestamp: number;
  overallPScore: number;
  driftHealthScore: number;
  fanOutHealthScore: number;
  anomalyHealthScore: number;
  tierLevel: number;
}

interface BaselineSnapshot {
  capturedAt: string;
  overallPScore: number;
  tierLabel: string;
  projectedScore?: number;
  serviceScores: Record<string, number>;
}

interface PythonPScoreResponse {
  engine: string;
  evaluatedAt: number;
  evaluationLatencyMs: number;
  overallPScore: number;
  maturityTier: MaturityTierInfo;
  weights: {
    drift: number;
    fanout: number;
    anomaly: number;
  };
  ahpValidation?: AHPValidationInfo;
  clusterSubScores: {
    driftHealthScore: number;
    fanOutHealthScore: number;
    anomalyHealthScore: number;
    avgDriftPenalty: number;
    avgFanOutPenalty: number;
    avgAnomalyPenalty: number;
    avgApdexScore?: number;
    avgTailLatencyRatio?: number;
  };
  pScoreHistory?: PScoreHistoryPoint[];
  serviceEvaluations: ServiceEvaluation[];
  recommendations: RecommendationItem[];
}

interface WeightPreset {
  id: string;
  label: string;
  drift: number;
  fanout: number;
  anomaly: number;
  a12: number;
  a13: number;
  a23: number;
  description: string;
}

type PerfTab = 'services' | 'recommendations' | 'advanced';

const SAATY_SCALE_OPTIONS: { value: number; label: string }[] = [
  { value: 0.2, label: '1/5 (0.20) — Strongly Inferior' },
  { value: 0.3333, label: '1/3 (0.33) — Moderately Inferior' },
  { value: 0.5, label: '1/2 (0.50) — Slightly Inferior' },
  { value: 1, label: '1 (1.00) — Equal Importance' },
  { value: 2, label: '2 (2.00) — Slightly Preferred' },
  { value: 3, label: '3 (3.00) — Moderately Preferred' },
  { value: 5, label: '5 (5.00) — Strongly Preferred' },
  { value: 7, label: '7 (7.00) — Very Strongly Preferred' },
  { value: 9, label: '9 (9.00) — Extremely Preferred' }
];

const WEIGHT_PRESETS: WeightPreset[] = [
  {
    id: 'BALANCED',
    label: 'Balanced (40/40/20)',
    drift: 0.4,
    fanout: 0.4,
    anomaly: 0.2,
    a12: 1,
    a13: 2,
    a23: 2,
    description: 'Default AHP weight distribution balancing temporal latency stability and topological fan-out.'
  },
  {
    id: 'LATENCY_CRITICAL',
    label: 'Latency-SLA Critical (55/25/20)',
    drift: 0.55,
    fanout: 0.25,
    anomaly: 0.2,
    a12: 2,
    a13: 3,
    a23: 1,
    description: 'Prioritizes OLS regression latency drift for strict P95/P99 SLA-bound payment & checkout pipelines.'
  },
  {
    id: 'MESH_HEAVY',
    label: 'High-Fan-Out Mesh (25/55/20)',
    drift: 0.25,
    fanout: 0.55,
    anomaly: 0.2,
    a12: 0.5,
    a13: 1,
    a23: 3,
    description: 'Prioritizes synchronous call-tree amplification and deep microservice dependency chains.'
  }
];

function classifyScoreToTier(pScore: number): MaturityTierInfo {
  if (pScore >= 85) {
    return {
      level: 4,
      tier: 'Level 4: Optimized (Proactive & Self-Optimizing)',
      shortLabel: 'Level 4: Optimized',
      summary: 'Sub-millisecond drift stability, well-attenuated call trees, and zero ML runtime anomalies.'
    };
  }
  if (pScore >= 70) {
    return {
      level: 3,
      tier: 'Level 3: Resilient (Observable & Stable)',
      shortLabel: 'Level 3: Resilient',
      summary: 'Healthy runtime telemetry with minor synchronous fan-out or mild temporal latency drift.'
    };
  }
  if (pScore >= 50) {
    return {
      level: 2,
      tier: 'Level 2: Managed (Emerging Bottlenecks)',
      shortLabel: 'Level 2: Managed',
      summary: 'Noticeable latency drift or unattenuated synchronous fan-out requiring caching or indexing.'
    };
  }
  return {
    level: 1,
    tier: 'Level 1: Reactive (Critical Degradation)',
    shortLabel: 'Level 1: Reactive',
    summary: 'Severe performance degradation across latency drift, deep call chains, or ML container anomalies.'
  };
}

function buildScenarioData(
  activeScenario: PerformanceScenarioId,
  liveData: PythonPScoreResponse | null
): PythonPScoreResponse | null {
  if (activeScenario === 'LIVE') return liveData;

  if (activeScenario === 'NOMINAL') {
    return {
      engine: 'Simulated Scenario: Nominal Optimal Flow (Level 4)',
      evaluatedAt: Date.now() / 1000,
      evaluationLatencyMs: 11.8,
      overallPScore: 91.5,
      maturityTier: classifyScoreToTier(91.5),
      weights: liveData?.weights || { drift: 0.4, fanout: 0.4, anomaly: 0.2 },
      ahpValidation: liveData?.ahpValidation,
      clusterSubScores: {
        driftHealthScore: 95.0,
        fanOutHealthScore: 92.0,
        anomalyHealthScore: 100.0,
        avgDriftPenalty: 0.02,
        avgFanOutPenalty: 0.05,
        avgAnomalyPenalty: 0.0,
        avgApdexScore: 0.995,
        avgTailLatencyRatio: 1.15
      },
      pScoreHistory: liveData?.pScoreHistory,
      recommendations: (liveData?.recommendations || []).slice(0, 2),
      serviceEvaluations: [
        {
          serviceId: 'order-service-1',
          hasTelemetry: true,
          pScore: 91.8,
          maturityTier: { level: 4, tier: 'Level 4: Optimized', shortLabel: 'Level 4', summary: 'Sub-millisecond drift' },
          apdexAndTail: { apdexScore: 0.995, apdexRating: 'EXCELLENT', tailLatencyRatio: 1.15, apdexThresholdMs: 50 },
          signals: {
            driftScore: 0.02,
            driftLevel: 'LOW',
            liveP95LatencyMs: 22.0,
            historicalBaselineMs: 21.0,
            fanOutScore: 0.05,
            fanOutLevel: 'LOW',
            directFanOutCount: 2,
            maxDependencyDepth: 2,
            executionPattern: 'PARALLEL_CONCURRENT',
            sequentialRatio: 0.0,
            isApiGateway: false,
            attenuationFactor: 1.0,
            anomalyScore: 0.0,
            isAnomaly: false,
            prefiltered: false,
            featureAttributions: { cpuPercent: 12, memoryPercent: 18, latencyPercent: 65, errorPercent: 5, dominantDriver: 'P95 Latency Nominal' }
          },
          penalties: { driftPenaltyPts: 1.2, fanOutPenaltyPts: 2.0, anomalyPenaltyPts: 0.0, totalPenaltyPts: 3.2 },
          rawMetrics: { cpuUsageMillicores: 120, memoryUsageMB: 68, avgResponseTimeMs: 16.5, p95LatencyMs: 22.0, p99LatencyMs: 25.3, rps: 64.0 }
        },
        {
          serviceId: 'payment-service-1',
          hasTelemetry: true,
          pScore: 93.0,
          maturityTier: { level: 4, tier: 'Level 4: Optimized', shortLabel: 'Level 4', summary: 'Optimal' },
          apdexAndTail: { apdexScore: 0.998, apdexRating: 'EXCELLENT', tailLatencyRatio: 1.12, apdexThresholdMs: 50 },
          signals: {
            driftScore: 0.01,
            driftLevel: 'LOW',
            liveP95LatencyMs: 18.0,
            historicalBaselineMs: 17.5,
            fanOutScore: 0.02,
            fanOutLevel: 'LOW',
            directFanOutCount: 1,
            maxDependencyDepth: 1,
            executionPattern: 'PARALLEL_CONCURRENT',
            sequentialRatio: 0.0,
            isApiGateway: false,
            attenuationFactor: 1.0,
            anomalyScore: 0.0,
            isAnomaly: false,
            prefiltered: false,
            featureAttributions: { cpuPercent: 10, memoryPercent: 15, latencyPercent: 70, errorPercent: 5, dominantDriver: 'Nominal' }
          },
          penalties: { driftPenaltyPts: 0.8, fanOutPenaltyPts: 1.0, anomalyPenaltyPts: 0.0, totalPenaltyPts: 1.8 },
          rawMetrics: { cpuUsageMillicores: 95, memoryUsageMB: 54, avgResponseTimeMs: 12.0, p95LatencyMs: 18.0, p99LatencyMs: 20.2, rps: 42.0 }
        },
        {
          serviceId: 'gateway-1',
          hasTelemetry: true,
          pScore: 89.8,
          maturityTier: { level: 4, tier: 'Level 4: Optimized', shortLabel: 'Level 4', summary: 'Optimal' },
          apdexAndTail: { apdexScore: 0.992, apdexRating: 'EXCELLENT', tailLatencyRatio: 1.18, apdexThresholdMs: 50 },
          signals: {
            driftScore: 0.03,
            driftLevel: 'LOW',
            liveP95LatencyMs: 24.5,
            historicalBaselineMs: 23.0,
            fanOutScore: 0.06,
            fanOutLevel: 'LOW',
            directFanOutCount: 4,
            maxDependencyDepth: 2,
            executionPattern: 'PARALLEL_CONCURRENT',
            sequentialRatio: 0.0,
            isApiGateway: true,
            attenuationFactor: 0.3,
            anomalyScore: 0.0,
            isAnomaly: false,
            prefiltered: false,
            featureAttributions: { cpuPercent: 15, memoryPercent: 20, latencyPercent: 60, errorPercent: 5, dominantDriver: 'Gateway Edge Traffic' }
          },
          penalties: { driftPenaltyPts: 1.5, fanOutPenaltyPts: 2.4, anomalyPenaltyPts: 0.0, totalPenaltyPts: 3.9 },
          rawMetrics: { cpuUsageMillicores: 140, memoryUsageMB: 78, avgResponseTimeMs: 18.0, p95LatencyMs: 24.5, p99LatencyMs: 28.9, rps: 110.0 }
        }
      ]
    };
  }

  if (activeScenario === 'SEQUENTIAL_N_PLUS_1') {
    return {
      engine: 'Simulated Scenario: Sequential N+1 DB Bottleneck (Level 2)',
      evaluatedAt: Date.now() / 1000,
      evaluationLatencyMs: 48.6,
      overallPScore: 63.8,
      maturityTier: classifyScoreToTier(63.8),
      weights: liveData?.weights || { drift: 0.4, fanout: 0.4, anomaly: 0.2 },
      ahpValidation: liveData?.ahpValidation,
      clusterSubScores: {
        driftHealthScore: 62.0,
        fanOutHealthScore: 55.0,
        anomalyHealthScore: 88.0,
        avgDriftPenalty: 0.38,
        avgFanOutPenalty: 0.45,
        avgAnomalyPenalty: 0.12,
        avgApdexScore: 0.81,
        avgTailLatencyRatio: 2.38
      },
      pScoreHistory: liveData?.pScoreHistory,
      recommendations: liveData?.recommendations || [],
      serviceEvaluations: [
        {
          serviceId: 'order-service-1',
          hasTelemetry: true,
          pScore: 61.5,
          maturityTier: { level: 2, tier: 'Level 2: Managed', shortLabel: 'Level 2: Managed', summary: 'Sequential Bottleneck' },
          apdexAndTail: { apdexScore: 0.785, apdexRating: 'FAIR', tailLatencyRatio: 2.42, apdexThresholdMs: 50 },
          signals: {
            driftScore: 0.42,
            driftLevel: 'HIGH',
            liveP95LatencyMs: 68.2,
            historicalBaselineMs: 22.0,
            fanOutScore: 0.48,
            fanOutLevel: 'HIGH',
            directFanOutCount: 3,
            maxDependencyDepth: 3,
            executionPattern: 'SEQUENTIAL_N_PLUS_1',
            sequentialRatio: 1.0,
            isApiGateway: false,
            attenuationFactor: 1.0,
            anomalyScore: 0.24,
            isAnomaly: false,
            prefiltered: false,
            featureAttributions: { cpuPercent: 35, memoryPercent: 20, latencyPercent: 40, errorPercent: 5, dominantDriver: 'Sequential N+1 Call-Tree' }
          },
          penalties: { driftPenaltyPts: 16.8, fanOutPenaltyPts: 19.2, anomalyPenaltyPts: 4.8, totalPenaltyPts: 40.8 },
          rawMetrics: { cpuUsageMillicores: 420, memoryUsageMB: 185, avgResponseTimeMs: 52.0, p95LatencyMs: 68.2, p99LatencyMs: 165.0, rps: 38.0 }
        },
        {
          serviceId: 'payment-service-1',
          hasTelemetry: true,
          pScore: 78.0,
          maturityTier: { level: 3, tier: 'Level 3: Resilient', shortLabel: 'Level 3', summary: 'Stable' },
          apdexAndTail: { apdexScore: 0.94, apdexRating: 'EXCELLENT', tailLatencyRatio: 1.35, apdexThresholdMs: 50 },
          signals: {
            driftScore: 0.12,
            driftLevel: 'LOW',
            liveP95LatencyMs: 28.0,
            historicalBaselineMs: 24.0,
            fanOutScore: 0.1,
            fanOutLevel: 'LOW',
            directFanOutCount: 1,
            maxDependencyDepth: 1,
            executionPattern: 'PARALLEL_CONCURRENT',
            sequentialRatio: 0.0,
            isApiGateway: false,
            attenuationFactor: 1.0,
            anomalyScore: 0.0,
            isAnomaly: false,
            prefiltered: false,
            featureAttributions: { cpuPercent: 18, memoryPercent: 22, latencyPercent: 55, errorPercent: 5, dominantDriver: 'P95 Latency' }
          },
          penalties: { driftPenaltyPts: 4.8, fanOutPenaltyPts: 4.0, anomalyPenaltyPts: 0.0, totalPenaltyPts: 8.8 },
          rawMetrics: { cpuUsageMillicores: 160, memoryUsageMB: 82, avgResponseTimeMs: 21.0, p95LatencyMs: 28.0, p99LatencyMs: 37.8, rps: 28.0 }
        }
      ]
    };
  }

  if (activeScenario === 'POD_WARMUP') {
    return {
      engine: 'Simulated Scenario: Pod Cold Start with 90s Grace Filter',
      evaluatedAt: Date.now() / 1000,
      evaluationLatencyMs: 18.0,
      overallPScore: 78.4,
      maturityTier: classifyScoreToTier(78.4),
      weights: liveData?.weights || { drift: 0.4, fanout: 0.4, anomaly: 0.2 },
      ahpValidation: liveData?.ahpValidation,
      clusterSubScores: {
        driftHealthScore: 85.0,
        fanOutHealthScore: 85.0,
        anomalyHealthScore: 100.0,
        avgDriftPenalty: 0.15,
        avgFanOutPenalty: 0.15,
        avgAnomalyPenalty: 0.0,
        avgApdexScore: 0.96,
        avgTailLatencyRatio: 1.35
      },
      pScoreHistory: liveData?.pScoreHistory,
      recommendations: liveData?.recommendations || [],
      serviceEvaluations: [
        {
          serviceId: 'order-service-1',
          hasTelemetry: true,
          pScore: 78.4,
          maturityTier: { level: 3, tier: 'Level 3: Resilient', shortLabel: 'Level 3: Resilient', summary: 'Warmup Suppressed' },
          apdexAndTail: { apdexScore: 0.96, apdexRating: 'EXCELLENT', tailLatencyRatio: 1.35, apdexThresholdMs: 50 },
          signals: {
            driftScore: 0.15,
            driftLevel: 'LOW',
            liveP95LatencyMs: 32.0,
            historicalBaselineMs: 26.0,
            fanOutScore: 0.15,
            fanOutLevel: 'LOW',
            directFanOutCount: 2,
            maxDependencyDepth: 2,
            executionPattern: 'PARALLEL_CONCURRENT',
            sequentialRatio: 0.0,
            isApiGateway: false,
            attenuationFactor: 1.0,
            anomalyScore: 0.0,
            isAnomaly: false,
            prefiltered: true,
            featureAttributions: { cpuPercent: 55, memoryPercent: 35, latencyPercent: 10, errorPercent: 0, dominantDriver: 'Pod Startup Grace Window (45s < 90s)' }
          },
          penalties: { driftPenaltyPts: 6.0, fanOutPenaltyPts: 6.0, anomalyPenaltyPts: 0.0, totalPenaltyPts: 12.0 },
          rawMetrics: { cpuUsageMillicores: 680, memoryUsageMB: 240, avgResponseTimeMs: 24.0, p95LatencyMs: 32.0, p99LatencyMs: 43.2, rps: 45.0 }
        }
      ]
    };
  }

  if (activeScenario === 'TRAFFIC_SPIKE') {
    return {
      engine: 'Simulated Scenario: 200 VU Traffic Spike Burst (Level 1)',
      evaluatedAt: Date.now() / 1000,
      evaluationLatencyMs: 22.4,
      overallPScore: 38.2,
      maturityTier: classifyScoreToTier(38.2),
      weights: liveData?.weights || { drift: 0.4, fanout: 0.4, anomaly: 0.2 },
      ahpValidation: liveData?.ahpValidation,
      clusterSubScores: {
        driftHealthScore: 35.0,
        fanOutHealthScore: 42.0,
        anomalyHealthScore: 28.0,
        avgDriftPenalty: 0.65,
        avgFanOutPenalty: 0.58,
        avgAnomalyPenalty: 0.72,
        avgApdexScore: 0.54,
        avgTailLatencyRatio: 3.25
      },
      pScoreHistory: liveData?.pScoreHistory,
      recommendations: liveData?.recommendations || [],
      serviceEvaluations: [
        {
          serviceId: 'order-service-1',
          hasTelemetry: true,
          pScore: 34.8,
          maturityTier: { level: 1, tier: 'Level 1: Reactive', shortLabel: 'Level 1', summary: 'Spike Anomaly Detected' },
          apdexAndTail: { apdexScore: 0.485, apdexRating: 'POOR', tailLatencyRatio: 3.45, apdexThresholdMs: 50 },
          signals: {
            driftScore: 0.78,
            driftLevel: 'CRITICAL',
            liveP95LatencyMs: 185.0,
            historicalBaselineMs: 22.0,
            fanOutScore: 0.62,
            fanOutLevel: 'HIGH',
            directFanOutCount: 4,
            maxDependencyDepth: 3,
            executionPattern: 'SEQUENTIAL_N_PLUS_1',
            sequentialRatio: 0.85,
            isApiGateway: false,
            attenuationFactor: 1.0,
            anomalyScore: 0.82,
            isAnomaly: true,
            prefiltered: false,
            featureAttributions: { cpuPercent: 42, memoryPercent: 28, latencyPercent: 25, errorPercent: 5, dominantDriver: 'CPU Saturation Surge' }
          },
          penalties: { driftPenaltyPts: 31.2, fanOutPenaltyPts: 24.8, anomalyPenaltyPts: 16.4, totalPenaltyPts: 72.4 },
          rawMetrics: { cpuUsageMillicores: 940, memoryUsageMB: 480, avgResponseTimeMs: 110.0, p95LatencyMs: 185.0, p99LatencyMs: 638.0, rps: 210.0 }
        },
        {
          serviceId: 'payment-service-1',
          hasTelemetry: true,
          pScore: 41.5,
          maturityTier: { level: 2, tier: 'Level 2: Managed', shortLabel: 'Level 2', summary: 'High Latency' },
          apdexAndTail: { apdexScore: 0.595, apdexRating: 'POOR', tailLatencyRatio: 3.05, apdexThresholdMs: 50 },
          signals: {
            driftScore: 0.65,
            driftLevel: 'HIGH',
            liveP95LatencyMs: 142.0,
            historicalBaselineMs: 24.0,
            fanOutScore: 0.45,
            fanOutLevel: 'MEDIUM',
            directFanOutCount: 2,
            maxDependencyDepth: 2,
            executionPattern: 'PARALLEL_CONCURRENT',
            sequentialRatio: 0.0,
            isApiGateway: false,
            attenuationFactor: 1.0,
            anomalyScore: 0.74,
            isAnomaly: true,
            prefiltered: false,
            featureAttributions: { cpuPercent: 38, memoryPercent: 32, latencyPercent: 25, errorPercent: 5, dominantDriver: 'RAM Footprint Spurt' }
          },
          penalties: { driftPenaltyPts: 26.0, fanOutPenaltyPts: 18.0, anomalyPenaltyPts: 14.8, totalPenaltyPts: 58.8 },
          rawMetrics: { cpuUsageMillicores: 880, memoryUsageMB: 420, avgResponseTimeMs: 85.0, p95LatencyMs: 142.0, p99LatencyMs: 433.0, rps: 180.0 }
        }
      ]
    };
  }

  return liveData;
}

export const PerformanceDimensionPage: React.FC = () => {
  const [data, setData] = useState<PythonPScoreResponse | null>(null);
  const [selectedServiceFilter, setSelectedServiceFilter] = useState<string>('ALL');
  const [activeTab, setActiveTab] = useState<PerfTab>('services');
  const [showScenarios, setShowScenarios] = useState<boolean>(false);
  const [showReportsMenu, setShowReportsMenu] = useState<boolean>(false);

  const [selectedPresetId, setSelectedPresetId] = useState<string>('BALANCED');
  const [useCustomPairwise, setUseCustomPairwise] = useState<boolean>(false);
  const [pairwiseJudgments, setPairwiseJudgments] = useState<{ a12: number; a13: number; a23: number }>({
    a12: 1,
    a13: 2,
    a23: 2
  });
  const [simulatedRecIds, setSimulatedRecIds] = useState<string[]>([]);
  const [capturedBaseline, setCapturedBaseline] = useState<BaselineSnapshot | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [isReportModalOpen, setIsReportModalOpen] = useState<boolean>(false);
  const [currentReport, setCurrentReport] = useState<PScoreExecutiveReport | null>(null);

  const [activeScenario, setActiveScenario] = useState<PerformanceScenarioId>('LIVE');
  const [selectedPatchRec, setSelectedPatchRec] = useState<RemediationRecommendation | null>(null);
  const [selectedTraceService, setSelectedTraceService] = useState<string | null>(null);

  const activePreset = useMemo(
    () => WEIGHT_PRESETS.find((p) => p.id === selectedPresetId) || WEIGHT_PRESETS[0],
    [selectedPresetId]
  );

  const fetchCompositePScore = useCallback(async () => {
    setIsRefreshing(true);
    try {
      const collected = TelemetryService.getCollectedServices();
      const activeFromStore = TelemetryService.getActiveService();
      if (activeFromStore && !collected.includes(activeFromStore)) {
        collected.push(activeFromStore);
      }
      let qs = `?w_drift=${activePreset.drift}&w_fanout=${activePreset.fanout}&w_anomaly=${activePreset.anomaly}`;
      if (collected.length > 0) {
        qs += `&services=${encodeURIComponent(collected.join(','))}`;
      }
      if (useCustomPairwise) {
        qs += `&a12=${pairwiseJudgments.a12}&a13=${pairwiseJudgments.a13}&a23=${pairwiseJudgments.a23}`;
      }
      const urls = [
        `/api/anomaly/pscore/evaluate${qs}`,
        `http://localhost:8000/pscore/evaluate${qs}`,
        `http://localhost:18002/pscore/evaluate${qs}`
      ];
      let payload: PythonPScoreResponse | null = null;

      for (const url of urls) {
        try {
          const res = await fetch(url);
          if (res.ok) {
            payload = await res.json();
            break;
          }
        } catch {
          // try fallback URL
        }
      }

      if (!payload) {
        throw new Error(
          'Unable to connect to Python FastAPI Composite P-Score Engine on port 8000 (/pscore/evaluate).'
        );
      }

      setData(payload);
      setErrorMsg(null);
      setLastUpdated(new Date());
    } catch (err: any) {
      setErrorMsg(err.message || 'Failed to connect to Python P-Score Engine (port 8000)');
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, [activePreset, useCustomPairwise, pairwiseJudgments]);

  useEffect(() => {
    fetchCompositePScore();
    const interval = setInterval(fetchCompositePScore, 60_000);
    return () => clearInterval(interval);
  }, [fetchCompositePScore]);

  const activeData = useMemo(
    () => buildScenarioData(activeScenario, data) || data,
    [activeScenario, data]
  );

  const activeEvals = useMemo(() => {
    return (activeData?.serviceEvaluations || []).filter((e) => e.hasTelemetry);
  }, [activeData]);

  const focusServiceId = useMemo(() => {
    return (
      (selectedServiceFilter !== 'ALL' ? selectedServiceFilter : null) ||
      TelemetryService.getActiveService() ||
      activeData?.serviceEvaluations?.[0]?.serviceId ||
      'order-service-1'
    );
  }, [selectedServiceFilter, activeData]);

  const handleOpenReport = useCallback(
    (serviceIdToFocus?: string) => {
      if (!activeData) return;
      const targetService = serviceIdToFocus || focusServiceId;
      const reportObj = ReportService.buildExecutiveReport(activeData, targetService);
      setCurrentReport(reportObj);
      setIsReportModalOpen(true);
    },
    [activeData, focusServiceId]
  );

  const filteredRecommendations = useMemo(() => {
    const recs = activeData?.recommendations || [];
    if (selectedServiceFilter === 'ALL') return recs;
    return recs.filter((r) => r.serviceId === selectedServiceFilter);
  }, [activeData, selectedServiceFilter]);

  const toggleSimulateRec = (recKey: string) => {
    setSimulatedRecIds((prev) =>
      prev.includes(recKey) ? prev.filter((id) => id !== recKey) : [...prev, recKey]
    );
  };

  const simulateAllFixes = () => {
    const allKeys = (activeData?.recommendations || []).map(
      (r) => r.id || `${r.serviceId}-${r.ruleId}`
    );
    setSimulatedRecIds(allKeys);
  };

  const resetSimulations = () => {
    setSimulatedRecIds([]);
  };

  const simulationSummary = useMemo(() => {
    const baseScore = activeData?.overallPScore ?? 0;
    const allRecs = activeData?.recommendations || [];
    const activeSimulatedRecs = allRecs.filter((r) =>
      simulatedRecIds.includes(r.id || `${r.serviceId}-${r.ruleId}`)
    );

    const serviceDeltaMap: Record<string, number> = {};
    for (const r of activeSimulatedRecs) {
      const delta = r.projectedServiceDeltaPts ?? 4.0;
      serviceDeltaMap[r.serviceId] = (serviceDeltaMap[r.serviceId] || 0) + delta;
    }

    const evals = activeData?.serviceEvaluations || [];
    let totalProjectedScore = 0;
    for (const ev of evals) {
      const gain = serviceDeltaMap[ev.serviceId] || 0;
      const proj = Math.min(100, ev.pScore + gain);
      totalProjectedScore += proj;
    }

    const projectedOverallScore =
      evals.length > 0 ? Math.min(100, totalProjectedScore / evals.length) : baseScore;
    const totalClusterGain = Math.max(0, projectedOverallScore - baseScore);
    const projectedTier = classifyScoreToTier(projectedOverallScore);

    return {
      isSimulating: activeSimulatedRecs.length > 0,
      simulatedCount: activeSimulatedRecs.length,
      baseScore,
      projectedOverallScore,
      totalClusterGain,
      projectedTier,
      serviceDeltaMap
    };
  }, [activeData, simulatedRecIds]);

  const handleCaptureBaseline = () => {
    if (!activeData) return;
    const svcMap: Record<string, number> = {};
    for (const s of activeData.serviceEvaluations) {
      svcMap[s.serviceId] = s.pScore;
    }
    setCapturedBaseline({
      capturedAt: new Date().toLocaleTimeString(),
      overallPScore: activeData.overallPScore,
      tierLabel: activeData.maturityTier.shortLabel,
      projectedScore: simulationSummary.isSimulating ? simulationSummary.projectedOverallScore : undefined,
      serviceScores: svcMap
    });
  };

  const avgLatency =
    activeEvals.length > 0
      ? activeEvals.reduce((sum, s) => sum + s.rawMetrics.p95LatencyMs, 0) / activeEvals.length
      : 0;
  const avgApdex =
    activeData?.clusterSubScores?.avgApdexScore ??
    (activeEvals.length > 0
      ? activeEvals.reduce((sum, s) => sum + (s.apdexAndTail?.apdexScore ?? 1), 0) / activeEvals.length
      : 1);
  const avgMemory =
    activeEvals.length > 0
      ? activeEvals.reduce((sum, s) => sum + s.rawMetrics.memoryUsageMB, 0) / activeEvals.length
      : 0;

  const heroVerdict = useMemo(() => {
    if (!activeData) return 'Connecting to Composite P-Score Engine...';
    const score = activeData.overallPScore;
    if (score >= 85) {
      return 'Optimal cluster stability across latency drift, call-tree coupling, and ML health.';
    }
    if (score >= 70) {
      return 'Stable runtime performance with minor optimization opportunities.';
    }
    if (score >= 50) {
      return 'Moderate degradation detected. Review Drift or Fan-Out recommendations.';
    }
    return 'Critical performance degradation detected across active microservices.';
  }, [activeData]);

  const crValue =
    activeData?.ahpValidation?.consistencyRatio ?? activeData?.ahpValidation?.consistencyRatioCR ?? 0;
  const ciValue =
    activeData?.ahpValidation?.consistencyIndex ?? activeData?.ahpValidation?.consistencyIndexCI ?? 0;
  const riValue =
    activeData?.ahpValidation?.randomIndex ?? activeData?.ahpValidation?.randomIndexRI ?? 0.58;
  const isAhpConsistent = activeData?.ahpValidation?.isConsistent ?? crValue < 0.1;

  const getTierBadgeColor = (level?: number) => {
    switch (level) {
      case 4:
        return 'border-emerald-500/40 bg-emerald-500/15 text-emerald-400';
      case 3:
        return 'border-sky-500/40 bg-sky-500/15 text-sky-400';
      case 2:
        return 'border-amber-500/40 bg-amber-500/15 text-amber-400';
      default:
        return 'border-rose-500/40 bg-rose-500/15 text-rose-400';
    }
  };

  const getCategoryBadge = (cat: RecommendationItem['category']) => {
    switch (cat) {
      case 'DATABASE_INDEXING':
        return (
          <span className="inline-flex items-center gap-1 rounded bg-sky-500/15 border border-sky-500/30 px-2 py-0.5 font-mono text-[10px] font-semibold text-sky-400">
            <Database className="h-3 w-3" /> DB INDEXING
          </span>
        );
      case 'REDIS_CACHING':
        return (
          <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 font-mono text-[10px] font-semibold text-emerald-400">
            <Layers className="h-3 w-3" /> REDIS CACHING
          </span>
        );
      case 'CONTAINER_BASE_IMAGE':
        return (
          <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 border border-amber-500/30 px-2 py-0.5 font-mono text-[10px] font-semibold text-amber-400">
            <Cpu className="h-3 w-3" /> CONTAINER &amp; HPA
          </span>
        );
    }
  };

  return (
    <PageContainer className="space-y-5">
      {/* Compact Pipeline Header & Microservice Switcher */}
      <PerformanceFlowHeader
        currentStep="pscore"
        services={(activeData?.serviceEvaluations || []).map((s) => s.serviceId)}
        selectedService={selectedServiceFilter === 'ALL' ? TelemetryService.getActiveService() : selectedServiceFilter}
        onSelectService={(svcId) => {
          setSelectedServiceFilter(svcId);
          TelemetryService.setActiveService(svcId);
        }}
        onAddService={(svcId) => {
          const trimmed = svcId.trim();
          if (!trimmed) return;
          const existing = TelemetryService.getCollectedServices();
          TelemetryService.setCollectedServices(
            existing.includes(trimmed) ? existing : [...existing, trimmed],
            trimmed
          );
          setSelectedServiceFilter(trimmed);
          fetchCompositePScore();
        }}
      />

      {/* Clean Header & Compact Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-bold tracking-tight text-text-primary flex items-center gap-2">
              <Zap className="h-6 w-6 text-brand-perf" />
              Performance Efficiency (P-Score)
            </h1>
            {!errorMsg && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-400">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                Live
              </span>
            )}
          </div>
          <p className="mt-1 text-sm text-text-secondary">
            Composite cluster performance score combining latency drift, call-tree fan-out, and ML anomalies.
            {lastUpdated && (
              <span className="ml-2 font-mono text-xs text-text-muted">
                · Updated {lastUpdated.toLocaleTimeString()}
              </span>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={fetchCompositePScore}
            disabled={isRefreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-secondary/50 px-3 py-2 text-xs font-medium text-text-primary hover:bg-surface-secondary transition-colors disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin text-brand-perf' : ''}`} />
            Refresh
          </button>

          <button
            type="button"
            onClick={() => setShowScenarios((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition-colors ${
              showScenarios || activeScenario !== 'LIVE'
                ? 'border-brand-perf bg-brand-perf/15 text-brand-perf'
                : 'border-border bg-surface-secondary/50 text-text-secondary hover:text-text-primary'
            }`}
          >
            <Sliders className="h-3.5 w-3.5" />
            {activeScenario === 'LIVE' ? 'Demo Scenarios' : `Scenario: ${activeScenario}`}
          </button>

          <div className="relative">
            <button
              type="button"
              onClick={() => setShowReportsMenu((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-brand-perf px-3.5 py-2 text-xs font-semibold text-slate-950 hover:opacity-90 transition-opacity"
            >
              <FileText className="h-3.5 w-3.5" />
              Reports &amp; Export
              <ChevronDown className="h-3.5 w-3.5" />
            </button>

            {showReportsMenu && (
              <div
                onMouseLeave={() => setShowReportsMenu(false)}
                className="absolute right-0 z-30 mt-1.5 w-56 rounded-xl border border-border bg-surface p-1.5 shadow-xl space-y-0.5"
              >
                <button
                  type="button"
                  onClick={() => {
                    setShowReportsMenu(false);
                    handleOpenReport();
                  }}
                  className="w-full flex items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-text-primary hover:bg-surface-secondary"
                >
                  <FileText className="h-3.5 w-3.5 text-brand-perf" />
                  Executive Report Preview
                </button>
                <Link
                  to={`/reports/summary?service=${encodeURIComponent(focusServiceId)}&autoPrint=true`}
                  target="_blank"
                  onClick={() => setShowReportsMenu(false)}
                  className="flex items-center gap-2 rounded-lg px-3 py-2 text-xs text-emerald-400 hover:bg-surface-secondary"
                >
                  <FileText className="h-3.5 w-3.5" />
                  Summary PDF
                </Link>
                <Link
                  to={`/reports/technical?service=${encodeURIComponent(focusServiceId)}&autoPrint=true`}
                  target="_blank"
                  onClick={() => setShowReportsMenu(false)}
                  className="flex items-center gap-2 rounded-lg px-3 py-2 text-xs text-amber-400 hover:bg-surface-secondary"
                >
                  <FileText className="h-3.5 w-3.5" />
                  Technical Audit PDF
                </Link>
                <div className="my-1 border-t border-border/60" />
                <a
                  href="/api/anomaly/export/research-benchmarks?format=csv"
                  download="pscore_research_benchmarks.csv"
                  onClick={() => setShowReportsMenu(false)}
                  className="flex items-center gap-2 rounded-lg px-3 py-2 text-xs text-sky-400 hover:bg-surface-secondary"
                >
                  <FileSpreadsheet className="h-3.5 w-3.5" />
                  Export Benchmarks (CSV)
                </a>
                <a
                  href="/api/anomaly/export/research-benchmarks?format=json"
                  download="pscore_research_benchmarks.json"
                  onClick={() => setShowReportsMenu(false)}
                  className="flex items-center gap-2 rounded-lg px-3 py-2 text-xs text-purple-400 hover:bg-surface-secondary"
                >
                  <Download className="h-3.5 w-3.5" />
                  Export Benchmarks (JSON)
                </a>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Collapsible Scenario Injector (Hidden by default to keep UI clean) */}
      {showScenarios && (
        <PerformanceScenarioInjector
          activeScenario={activeScenario}
          onSelectScenario={setActiveScenario}
          onRefreshLive={fetchCompositePScore}
        />
      )}

      {/* Offline Banner */}
      {errorMsg && (
        <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <XCircle className="h-4 w-4 text-rose-400 shrink-0" />
            <span>
              {errorMsg} Ensure <strong>pscore-anomaly-detection</strong> (:8000) is running.
            </span>
          </div>
          <button
            type="button"
            onClick={fetchCompositePScore}
            className="px-2.5 py-1 rounded bg-rose-500/20 text-rose-200 hover:bg-rose-500/30 font-mono text-[11px]"
          >
            Retry
          </button>
        </div>
      )}

      {/* Hero P-Score Overview Card */}
      <div className="rounded-xl border border-brand-perf/25 bg-surface p-5 shadow-sm">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-6">
          <div className="flex flex-col sm:flex-row items-start sm:items-center gap-5">
            <div className="flex flex-col items-center justify-center rounded-xl border border-brand-perf/30 bg-surface-secondary/30 px-6 py-4 min-w-[136px]">
              <span className="text-[10px] font-mono uppercase tracking-wider text-text-muted">
                Composite P-Score
              </span>
              <div className="flex items-baseline gap-1 mt-0.5">
                <span className="text-4xl font-extrabold font-mono text-brand-perf tracking-tight">
                  {isLoading || !activeData ? '--' : activeData.overallPScore.toFixed(1)}
                </span>
                <span className="text-sm font-mono text-text-muted">/100</span>
              </div>
              {simulationSummary.isSimulating && (
                <span className="mt-1 font-mono text-xs font-bold text-emerald-400">
                  → {simulationSummary.projectedOverallScore.toFixed(1)} (+{simulationSummary.totalClusterGain.toFixed(1)})
                </span>
              )}
            </div>

            <div className="space-y-1.5">
              {activeData?.maturityTier && (
                <span
                  className={`inline-block rounded-full border px-3 py-0.5 font-mono text-xs font-semibold ${getTierBadgeColor(
                    activeData.maturityTier.level
                  )}`}
                >
                  {activeData.maturityTier.tier}
                </span>
              )}
              <p className="text-sm text-text-secondary max-w-xl">{heroVerdict}</p>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 font-mono">
            <div className="rounded-lg border border-border/70 bg-surface-secondary/20 px-3.5 py-2.5">
              <div className="text-[10px] uppercase text-text-muted">Avg P95 Latency</div>
              <div className="text-base font-bold text-text-primary mt-0.5">
                {activeEvals.length > 0 ? `${avgLatency.toFixed(1)} ms` : '--'}
              </div>
            </div>
            <div className="rounded-lg border border-border/70 bg-surface-secondary/20 px-3.5 py-2.5">
              <div className="text-[10px] uppercase text-text-muted">Cluster Apdex</div>
              <div className="text-base font-bold text-emerald-400 mt-0.5">
                {avgApdex.toFixed(3)}
              </div>
            </div>
            <div className="rounded-lg border border-border/70 bg-surface-secondary/20 px-3.5 py-2.5">
              <div className="text-[10px] uppercase text-text-muted">Live Services</div>
              <div className="text-base font-bold text-text-primary mt-0.5">
                {activeEvals.length}
              </div>
            </div>
            <div className="rounded-lg border border-border/70 bg-surface-secondary/20 px-3.5 py-2.5">
              <div className="text-[10px] uppercase text-text-muted">Avg Memory</div>
              <div className="text-base font-bold text-text-primary mt-0.5">
                {activeEvals.length > 0 ? `${avgMemory.toFixed(0)} MB` : '--'}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 3 Sub-Engine Health Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <Card className="border-border bg-surface-secondary/15">
          <CardContent className="p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-text-primary flex items-center gap-1.5">
                <TrendingUp className="h-4 w-4 text-sky-400" />
                1A. Latency Drift ({Math.round((activeData?.weights?.drift ?? 0.4) * 100)}%)
              </span>
              <span className="font-mono text-sm font-bold text-sky-400">
                {activeData?.clusterSubScores?.driftHealthScore ?? 100}/100
              </span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-surface-secondary overflow-hidden">
              <div
                className="h-full bg-sky-400 transition-all duration-500"
                style={{ width: `${activeData?.clusterSubScores?.driftHealthScore ?? 100}%` }}
              />
            </div>
            <div className="flex items-center justify-between text-xs pt-0.5">
              <span className="font-mono text-text-muted">
                Penalty: {(activeData?.clusterSubScores?.avgDriftPenalty ?? 0).toFixed(3)}
              </span>
              <Link
                to="/dimensions/performance/drift"
                className="inline-flex items-center gap-1 font-medium text-sky-400 hover:underline"
              >
                Inspect <ArrowUpRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          </CardContent>
        </Card>

        <Card className="border-border bg-surface-secondary/15">
          <CardContent className="p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-text-primary flex items-center gap-1.5">
                <GitBranch className="h-4 w-4 text-brand-perf" />
                1B. Call-Tree Fan-Out ({Math.round((activeData?.weights?.fanout ?? 0.4) * 100)}%)
              </span>
              <span className="font-mono text-sm font-bold text-brand-perf">
                {activeData?.clusterSubScores?.fanOutHealthScore ?? 100}/100
              </span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-surface-secondary overflow-hidden">
              <div
                className="h-full bg-brand-perf transition-all duration-500"
                style={{ width: `${activeData?.clusterSubScores?.fanOutHealthScore ?? 100}%` }}
              />
            </div>
            <div className="flex items-center justify-between text-xs pt-0.5">
              <span className="font-mono text-text-muted">
                Penalty: {(activeData?.clusterSubScores?.avgFanOutPenalty ?? 0).toFixed(3)}
              </span>
              <Link
                to="/dimensions/performance/fanout"
                className="inline-flex items-center gap-1 font-medium text-brand-perf hover:underline"
              >
                Inspect <ArrowUpRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          </CardContent>
        </Card>

        <Card className="border-border bg-surface-secondary/15">
          <CardContent className="p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-text-primary flex items-center gap-1.5">
                <Sparkles className="h-4 w-4 text-amber-400" />
                1C. ML Anomaly ({Math.round((activeData?.weights?.anomaly ?? 0.2) * 100)}%)
              </span>
              <span className="font-mono text-sm font-bold text-amber-400">
                {activeData?.clusterSubScores?.anomalyHealthScore ?? 100}/100
              </span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-surface-secondary overflow-hidden">
              <div
                className="h-full bg-amber-400 transition-all duration-500"
                style={{ width: `${activeData?.clusterSubScores?.anomalyHealthScore ?? 100}%` }}
              />
            </div>
            <div className="flex items-center justify-between text-xs pt-0.5">
              <span className="font-mono text-text-muted">
                Penalty: {(activeData?.clusterSubScores?.avgAnomalyPenalty ?? 0).toFixed(3)}
              </span>
              <Link
                to="/dimensions/performance/anomaly"
                className="inline-flex items-center gap-1 font-medium text-amber-400 hover:underline"
              >
                Inspect <ArrowUpRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Simple 3-Tab Workspace */}
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-2">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setActiveTab('services')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition-colors ${
                activeTab === 'services'
                  ? 'bg-brand-perf/15 text-brand-perf border border-brand-perf/40'
                  : 'text-text-secondary hover:text-text-primary hover:bg-surface-secondary/50'
              }`}
            >
              <Server className="h-3.5 w-3.5" />
              Microservices ({activeData?.serviceEvaluations?.length ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('recommendations')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition-colors ${
                activeTab === 'recommendations'
                  ? 'bg-brand-perf/15 text-brand-perf border border-brand-perf/40'
                  : 'text-text-secondary hover:text-text-primary hover:bg-surface-secondary/50'
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Optimizations ({filteredRecommendations.length})
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('advanced')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition-colors ${
                activeTab === 'advanced'
                  ? 'bg-brand-perf/15 text-brand-perf border border-brand-perf/40'
                  : 'text-text-secondary hover:text-text-primary hover:bg-surface-secondary/50'
              }`}
            >
              <Scale className="h-3.5 w-3.5" />
              Advanced (AHP &amp; SRE)
            </button>
          </div>

          {/* Service Filter Pills (for Services & Recommendations tabs) */}
          {activeTab !== 'advanced' && (activeData?.serviceEvaluations?.length ?? 0) > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setSelectedServiceFilter('ALL')}
                className={`rounded-md border px-2.5 py-1 font-mono text-xs transition-colors ${
                  selectedServiceFilter === 'ALL'
                    ? 'border-brand-perf bg-brand-perf/15 text-brand-perf font-semibold'
                    : 'border-border bg-surface text-text-secondary hover:text-text-primary'
                }`}
              >
                All
              </button>
              {(activeData?.serviceEvaluations || []).map((s) => (
                <button
                  key={s.serviceId}
                  type="button"
                  onClick={() => {
                    setSelectedServiceFilter(s.serviceId);
                    TelemetryService.setActiveService(s.serviceId);
                  }}
                  className={`rounded-md border px-2.5 py-1 font-mono text-xs transition-colors ${
                    selectedServiceFilter === s.serviceId
                      ? 'border-brand-perf bg-brand-perf/15 text-brand-perf font-semibold'
                      : 'border-border bg-surface text-text-secondary hover:text-text-primary'
                  }`}
                >
                  {s.serviceId}
                </button>
              ))}
            </div>
          )}
        </div>

        {/* TAB 1: MICROSERVICES */}
        {activeTab === 'services' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {(activeData?.serviceEvaluations || [])
              .filter((s) => selectedServiceFilter === 'ALL' || s.serviceId === selectedServiceFilter)
              .map((svc) => {
                const simDelta = simulationSummary.serviceDeltaMap[svc.serviceId] || 0;
                const projectedSvcScore = Math.min(100, svc.pScore + simDelta);
                const driver = svc.signals.featureAttributions?.dominantDriver;

                return (
                  <Card key={svc.serviceId} className="border-border bg-surface-secondary/15">
                    <CardContent className="p-4 space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-sm font-bold text-text-primary">
                            {svc.serviceId}
                          </span>
                          {svc.hasTelemetry ? (
                            <span className="inline-flex items-center gap-1 text-[11px] text-emerald-400">
                              <CheckCircle2 className="h-3.5 w-3.5" /> Live
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-[11px] text-rose-400">
                              <XCircle className="h-3.5 w-3.5" /> Offline
                            </span>
                          )}
                          {svc.signals.isApiGateway && (
                            <span className="rounded bg-sky-500/15 border border-sky-500/30 px-1.5 py-0.5 font-mono text-[10px] text-sky-400">
                              Gateway
                            </span>
                          )}
                        </div>

                        <div className="flex items-center gap-2">
                          <span
                            className={`rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${getTierBadgeColor(
                              svc.maturityTier.level
                            )}`}
                          >
                            {svc.maturityTier.shortLabel}
                          </span>
                          <span className="font-mono text-lg font-bold text-brand-perf">
                            {svc.pScore.toFixed(1)}
                            <span className="text-xs text-text-muted">/100</span>
                          </span>
                          {simDelta > 0 && (
                            <span className="font-mono text-xs font-bold text-emerald-400">
                              → {projectedSvcScore.toFixed(1)}
                            </span>
                          )}
                        </div>
                      </div>

                      {/* Penalties */}
                      <div className="grid grid-cols-3 gap-2 rounded-lg border border-border/50 bg-surface/60 px-3 py-2 font-mono text-[11px]">
                        <div>
                          <span className="text-text-muted">Drift: </span>
                          <strong className="text-sky-400">-{svc.penalties.driftPenaltyPts}</strong>
                        </div>
                        <div>
                          <span className="text-text-muted">Fan-Out: </span>
                          <strong className="text-brand-perf">-{svc.penalties.fanOutPenaltyPts}</strong>
                        </div>
                        <div>
                          <span className="text-text-muted">ML: </span>
                          <strong className="text-amber-400">-{svc.penalties.anomalyPenaltyPts}</strong>
                        </div>
                      </div>

                      {/* Runtime Metrics & Driver */}
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono text-text-secondary">
                        <div className="flex flex-wrap items-center gap-3">
                          <span>P95: <strong className="text-text-primary">{svc.rawMetrics.p95LatencyMs}ms</strong></span>
                          <span>Apdex: <strong className="text-emerald-400">{svc.apdexAndTail?.apdexScore?.toFixed(2) ?? '0.99'}</strong></span>
                          <span>CPU: {svc.rawMetrics.cpuUsageMillicores}m</span>
                          <span>RAM: {svc.rawMetrics.memoryUsageMB}MB</span>
                        </div>
                        {driver && (
                          <span className="text-[11px] text-text-muted truncate max-w-[200px]" title={driver}>
                            Driver: <strong className="text-text-secondary">{driver}</strong>
                          </span>
                        )}
                      </div>

                      {/* Compact Actions */}
                      <div className="flex items-center justify-end gap-1.5 border-t border-border/40 pt-2.5">
                        <button
                          type="button"
                          onClick={() => setSelectedTraceService(svc.serviceId)}
                          className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-[11px] font-medium text-sky-400 hover:bg-sky-500/20"
                        >
                          <GitBranch className="h-3 w-3" /> Trace
                        </button>
                        <Link
                          to={`/reports/summary?service=${encodeURIComponent(svc.serviceId)}&autoPrint=true`}
                          target="_blank"
                          className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-medium text-emerald-400 hover:bg-emerald-500/20"
                        >
                          <FileText className="h-3 w-3" /> Summary
                        </Link>
                        <Link
                          to={`/reports/technical?service=${encodeURIComponent(svc.serviceId)}&autoPrint=true`}
                          target="_blank"
                          className="inline-flex items-center gap-1 rounded border border-amber-400/30 bg-amber-400/10 px-2.5 py-1 text-[11px] font-medium text-amber-400 hover:bg-amber-400/20"
                        >
                          <FileText className="h-3 w-3" /> Technical
                        </Link>
                      </div>
                    </CardContent>
                  </Card>
                );
              })}
          </div>
        )}

        {/* TAB 2: OPTIMIZATIONS & SIMULATOR */}
        {activeTab === 'recommendations' && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-text-secondary">
                Simulate architectural fixes or inspect copy-pasteable patches for detected bottlenecks.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={handleCaptureBaseline}
                  className="inline-flex items-center gap-1.5 rounded-md border border-sky-500/40 bg-sky-500/15 px-2.5 py-1.5 text-xs font-medium text-sky-400 hover:bg-sky-500/25"
                >
                  <Camera className="h-3.5 w-3.5" /> Capture Baseline
                </button>
                <button
                  type="button"
                  onClick={simulateAllFixes}
                  className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1.5 text-xs font-medium text-emerald-400 hover:bg-emerald-500/25"
                >
                  <Play className="h-3.5 w-3.5" /> Simulate All
                </button>
                {simulationSummary.isSimulating && (
                  <button
                    type="button"
                    onClick={resetSimulations}
                    className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs text-text-secondary hover:text-text-primary"
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> Reset
                  </button>
                )}
              </div>
            </div>

            {capturedBaseline && activeData && (
              <div className="rounded-lg border border-sky-500/40 bg-sky-500/10 p-3.5 flex flex-wrap items-center justify-between gap-4">
                <div className="text-xs text-text-secondary">
                  <strong className="text-sky-400">Baseline ({capturedBaseline.capturedAt}):</strong>{' '}
                  {capturedBaseline.overallPScore.toFixed(1)} → Live: {activeData.overallPScore.toFixed(1)} (
                  {activeData.overallPScore - capturedBaseline.overallPScore >= 0 ? '+' : ''}
                  {(activeData.overallPScore - capturedBaseline.overallPScore).toFixed(1)} pts)
                </div>
                <button
                  type="button"
                  onClick={() => setCapturedBaseline(null)}
                  className="rounded border border-border bg-surface px-2 py-0.5 text-[11px] text-text-muted hover:text-text-primary"
                >
                  Clear
                </button>
              </div>
            )}

            {simulationSummary.isSimulating && (
              <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3.5 flex flex-wrap items-center justify-between gap-4 font-mono text-xs">
                <span className="text-emerald-400 font-semibold">
                  Projected P-Score ({simulationSummary.simulatedCount} fixes):{' '}
                  {simulationSummary.baseScore.toFixed(1)} → {simulationSummary.projectedOverallScore.toFixed(1)} (+
                  {simulationSummary.totalClusterGain.toFixed(1)} pts)
                </span>
                <span
                  className={`rounded border px-2 py-0.5 font-semibold ${getTierBadgeColor(
                    simulationSummary.projectedTier.level
                  )}`}
                >
                  {simulationSummary.projectedTier.shortLabel}
                </span>
              </div>
            )}

            {filteredRecommendations.length === 0 ? (
              <Card className="border-border">
                <CardContent className="p-8 text-center text-xs text-text-muted">
                  No optimization recommendations triggered for the current selection.
                </CardContent>
              </Card>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {filteredRecommendations.map((rec, idx) => {
                  const recKey = rec.id || `${rec.serviceId}-${rec.ruleId}`;
                  const isSimulated = simulatedRecIds.includes(recKey);

                  return (
                    <div
                      key={`${recKey}-${idx}`}
                      className={`rounded-xl border p-4 flex flex-col justify-between space-y-3 transition-colors ${
                        isSimulated
                          ? 'border-emerald-500/60 bg-emerald-500/10'
                          : 'border-border bg-surface-secondary/20'
                      }`}
                    >
                      <div className="space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            {getCategoryBadge(rec.category)}
                            <span className="rounded bg-surface px-2 py-0.5 font-mono text-[11px] font-semibold text-text-primary border border-border">
                              {rec.serviceId}
                            </span>
                          </div>
                          <span
                            className={`rounded px-2 py-0.5 font-mono text-[10px] font-bold ${
                              rec.impact === 'HIGH'
                                ? 'bg-rose-500/15 text-rose-400 border border-rose-500/30'
                                : 'bg-amber-500/15 text-amber-400 border border-amber-500/30'
                            }`}
                          >
                            {rec.impact} IMPACT
                          </span>
                        </div>
                        <h4 className="text-sm font-semibold text-text-primary">{rec.title}</h4>
                        <p className="text-xs leading-relaxed text-text-secondary">{rec.description}</p>
                      </div>

                      <div className="pt-2 border-t border-border/50 flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                        <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-emerald-400 font-semibold">
                          {rec.expectedPScoreImprovement}
                        </span>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => setSelectedPatchRec(rec)}
                            className="inline-flex items-center gap-1 rounded border border-sky-500/40 bg-sky-500/10 hover:bg-sky-500/20 px-2.5 py-1 text-xs font-medium text-sky-400"
                          >
                            <Code2 className="h-3 w-3" /> Patch
                          </button>
                          <button
                            type="button"
                            onClick={() => toggleSimulateRec(recKey)}
                            className={`rounded px-2.5 py-1 text-xs font-semibold border transition-colors ${
                              isSimulated
                                ? 'border-emerald-400 bg-emerald-500 text-slate-950'
                                : 'border-brand-perf/50 bg-brand-perf/15 text-brand-perf hover:bg-brand-perf/25'
                            }`}
                          >
                            {isSimulated ? '✓ Simulated' : 'Simulate Fix'}
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* TAB 3: ADVANCED (AHP WEIGHTS, ERROR BUDGET & CROSS-PILLAR) */}
        {activeTab === 'advanced' && (
          <div className="space-y-5">
            {/* AHP Weight Profile & Matrix */}
            <Card className="border-border bg-surface-secondary/15">
              <CardHeader className="border-b border-border/60 pb-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <CardTitle className="text-sm font-semibold flex items-center gap-2 text-text-primary">
                    <Scale className="h-4 w-4 text-sky-400" />
                    AHP Weight Profiles &amp; Consistency Validation
                  </CardTitle>
                  <div className="flex items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-mono text-[11px] font-semibold border ${
                        isAhpConsistent
                          ? 'bg-emerald-500/15 border-emerald-500/30 text-emerald-400'
                          : 'bg-rose-500/15 border-rose-500/30 text-rose-400'
                      }`}
                    >
                      {isAhpConsistent ? <CheckCircle2 className="h-3 w-3" /> : <AlertTriangle className="h-3 w-3" />}
                      CR = {crValue.toFixed(4)}
                    </span>
                    <Link
                      to="/dimensions/performance/calculation"
                      className="rounded border border-brand-perf/40 bg-brand-perf/10 hover:bg-brand-perf/20 px-2.5 py-1 font-mono text-[11px] text-brand-perf font-medium inline-flex items-center gap-1"
                    >
                      <Calculator className="h-3 w-3" /> Formulas
                    </Link>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="p-4 space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  {WEIGHT_PRESETS.map((preset) => (
                    <button
                      key={preset.id}
                      type="button"
                      onClick={() => {
                        setSelectedPresetId(preset.id);
                        setUseCustomPairwise(false);
                        setPairwiseJudgments({ a12: preset.a12, a13: preset.a13, a23: preset.a23 });
                      }}
                      className={`rounded-lg border p-2.5 text-left transition-colors ${
                        !useCustomPairwise && selectedPresetId === preset.id
                          ? 'border-brand-perf bg-brand-perf/15 text-text-primary'
                          : 'border-border bg-surface text-text-secondary hover:text-text-primary'
                      }`}
                    >
                      <div className="font-mono text-xs font-bold text-brand-perf">
                        {preset.drift * 100}% / {preset.fanout * 100}% / {preset.anomaly * 100}%
                      </div>
                      <div className="text-xs font-medium mt-0.5">{preset.label.split(' (')[0]}</div>
                    </button>
                  ))}
                </div>

                <div className="flex items-center justify-between text-xs text-text-muted">
                  <span>{activePreset.description}</span>
                  <button
                    type="button"
                    onClick={() => setUseCustomPairwise((prev) => !prev)}
                    className="rounded border border-border bg-surface px-2.5 py-1 font-mono text-[11px] text-text-secondary hover:text-text-primary shrink-0"
                  >
                    {useCustomPairwise ? 'Hide Custom Pairwise' : 'Customize Saaty 1–9'}
                  </button>
                </div>

                {useCustomPairwise && (
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 rounded-lg border border-sky-500/30 bg-sky-500/5 p-3 text-xs">
                    <div>
                      <label className="block font-mono text-[10px] text-text-secondary mb-1">
                        a₁₂ (Drift vs. Fan-Out)
                      </label>
                      <select
                        value={pairwiseJudgments.a12}
                        onChange={(e) =>
                          setPairwiseJudgments((p) => ({ ...p, a12: parseFloat(e.target.value) }))
                        }
                        className="w-full rounded border border-border bg-surface px-2 py-1 font-mono text-[11px] text-text-primary"
                      >
                        {SAATY_SCALE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>{opt.label}</option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block font-mono text-[10px] text-text-secondary mb-1">
                        a₁₃ (Drift vs. ML Anomaly)
                      </label>
                      <select
                        value={pairwiseJudgments.a13}
                        onChange={(e) =>
                          setPairwiseJudgments((p) => ({ ...p, a13: parseFloat(e.target.value) }))
                        }
                        className="w-full rounded border border-border bg-surface px-2 py-1 font-mono text-[11px] text-text-primary"
                      >
                        {SAATY_SCALE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>{opt.label}</option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block font-mono text-[10px] text-text-secondary mb-1">
                        a₂₃ (Fan-Out vs. ML Anomaly)
                      </label>
                      <select
                        value={pairwiseJudgments.a23}
                        onChange={(e) =>
                          setPairwiseJudgments((p) => ({ ...p, a23: parseFloat(e.target.value) }))
                        }
                        className="w-full rounded border border-border bg-surface px-2 py-1 font-mono text-[11px] text-text-primary"
                      >
                        {SAATY_SCALE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>{opt.label}</option>
                        ))}
                      </select>
                    </div>
                  </div>
                )}

                {activeData?.ahpValidation && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 font-mono text-[11px]">
                    <div className="rounded-lg border border-border/70 bg-surface/80 p-3">
                      <table className="w-full text-right">
                        <thead>
                          <tr className="text-text-muted border-b border-border/50">
                            <th className="text-left py-1">Signal</th>
                            <th className="py-1">Drift</th>
                            <th className="py-1">FanOut</th>
                            <th className="py-1">ML</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-border/30">
                          {activeData.ahpValidation.pairwiseMatrix.map((row, rIdx) => (
                            <tr key={rIdx}>
                              <td className="text-left py-1 font-semibold text-text-secondary">
                                {rIdx === 0 ? 'Drift' : rIdx === 1 ? 'FanOut' : 'ML'}
                              </td>
                              {row.map((val, cIdx) => (
                                <td key={cIdx} className="py-1 text-text-primary">{val.toFixed(2)}</td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="rounded-lg border border-border/70 bg-surface/80 p-3 flex flex-col justify-between space-y-1.5">
                      <div className="flex justify-between">
                        <span className="text-text-muted">λ_max:</span>
                        <span className="text-text-primary font-bold">{activeData.ahpValidation.lambdaMax.toFixed(4)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-text-muted">CI / RI:</span>
                        <span className="text-text-primary">{ciValue.toFixed(4)} / {riValue}</span>
                      </div>
                      <div className="flex justify-between border-t border-border/50 pt-1.5">
                        <span className="text-text-secondary font-semibold">Consistency Ratio:</span>
                        <span className={isAhpConsistent ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                          {crValue.toFixed(4)} ({isAhpConsistent ? 'Consistent' : 'Revise'})
                        </span>
                      </div>
                    </div>
                  </div>
                )}

                {activeData?.pScoreHistory && activeData.pScoreHistory.length > 0 && (
                  <div className="rounded-lg border border-border/70 bg-surface/80 p-3 space-y-2">
                    <div className="flex items-center justify-between text-xs font-medium text-text-secondary">
                      <span>Recent Evaluation History</span>
                      <span className="font-mono text-[10px] text-text-muted">
                        Last {Math.min(20, activeData.pScoreHistory.length)} runs
                      </span>
                    </div>
                    <div className="h-16 flex items-end gap-1.5 pt-1 border-b border-border/60">
                      {activeData.pScoreHistory.slice(-20).map((pt, idx) => {
                        const heightPct = Math.max(12, Math.min(100, pt.overallPScore));
                        const barColor =
                          pt.overallPScore >= 85
                            ? 'bg-emerald-400/80'
                            : pt.overallPScore >= 70
                            ? 'bg-sky-400/80'
                            : pt.overallPScore >= 50
                            ? 'bg-amber-400/80'
                            : 'bg-rose-400/80';
                        return (
                          <div
                            key={`${pt.timestamp}-${idx}`}
                            className="flex-1 flex flex-col items-center"
                            title={`P-Score: ${pt.overallPScore.toFixed(1)} (Tier L${pt.tierLevel})`}
                          >
                            <div
                              className={`w-full rounded-t ${barColor}`}
                              style={{ height: `${(heightPct / 100) * 52}px` }}
                            />
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>

            {/* SRE Error Budget Burn Rate */}
            <ErrorBudgetBurnWidget
              sloTargetPct={99.9}
              avgLatencyMs={avgLatency}
              latencyThresholdMs={150.0}
              driftPenalty={activeData?.clusterSubScores?.avgDriftPenalty ?? 0.05}
              activeServicesCount={activeEvals.length}
            />

            {/* Cross-Pillar Maturity */}
            <MultiPillarMaturityCard serviceId={focusServiceId} />
          </div>
        )}
      </div>

      {/* Bottom Step Navigation Footer */}
      <PerformanceStepFooter currentStep="pscore" />

      {/* Modals */}
      <PScoreExecutiveReportModal
        isOpen={isReportModalOpen}
        onClose={() => setIsReportModalOpen(false)}
        report={currentReport}
      />
      <RemediationPatchModal
        isOpen={Boolean(selectedPatchRec)}
        onClose={() => setSelectedPatchRec(null)}
        recommendation={selectedPatchRec}
      />
      <TraceWaterfallModal
        isOpen={Boolean(selectedTraceService)}
        onClose={() => setSelectedTraceService(null)}
        serviceId={selectedTraceService || 'order-service-1'}
      />
    </PageContainer>
  );
};
