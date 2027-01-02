import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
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
  Cpu,
  Activity,
  Zap,
  Maximize2,
  ShieldCheck
} from 'lucide-react';
import { PageContainer } from '../components/layout/PageContainer';
import { TelemetryService } from '../services/telemetry';
import {
  PerformanceFlowHeader,
  PerformanceStepFooter
} from '../components/performace/PerformanceFlowNav';
import {
  EditorialHighlight,
  EditorialNodesDoodle,
  EditorialSparkle,
  ShellBackdropArc
} from '../components/performace/PerformanceEditorialAccents';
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
  sScore?: number;
  opScore?: number;
  gateApplied?: boolean;
  scalabilityGateApplied?: boolean;
  maturityTier: MaturityTierInfo;
  scalabilityTier?: MaturityTierInfo;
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
    throughputScore?: number;
    throughputLevel?: string;
    observedRps?: number;
    successfulRps?: number;
    baselineRps?: number;
    capacityRetentionPct?: number;
    resourceScore?: number;
    resourceLevel?: string;
    cpuUtilizationPct?: number;
    memoryUtilizationPct?: number;
    cpuPerRequestMillicores?: number;
    memoryPerRequestMB?: number;
    anomalyScore: number;
    isAnomaly: boolean;
    prefiltered: boolean;
    featureAttributions?: FeatureAttributionsInfo;
    scalingResponsivenessScore?: number;
    scalingResponsivenessLevel?: string;
    resourceElasticityScore?: number;
    resourceElasticityLevel?: string;
    scalingStabilityScore?: number;
    scalingStabilityLevel?: string;
  };
  penalties: {
    driftPenaltyPts: number;
    fanOutPenaltyPts: number;
    throughputPenaltyPts?: number;
    resourcePenaltyPts?: number;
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
    httpErrorRate?: number;
    uptimeSeconds?: number;
    podReplicaCount?: number;
    hpaTriggerEvents?: number;
    podSpinUpLagSec?: number;
  };
  normalizationProfile?: {
    cpuLimitMillicores?: number;
    memoryLimitMB?: number;
    latencySloMs?: number;
  };
}

interface RecommendationItem {
  id?: string;
  ruleId: string;
  serviceId: string;
  category:
    | 'DATABASE_INDEXING'
    | 'REDIS_CACHING'
    | 'CONTAINER_BASE_IMAGE'
    | 'THROUGHPUT_OPTIMIZATION'
    | 'RESOURCE_EFFICIENCY'
    | 'SCALING_RESPONSIVENESS'
    | 'RESOURCE_ELASTICITY'
    | 'SCALING_STABILITY';
  title: string;
  impact: 'HIGH' | 'MEDIUM' | 'LOW';
  effort: 'HIGH' | 'MEDIUM' | 'LOW';
  description: string;
  expectedPScoreImprovement: string;
  expectedSScoreImprovement?: string;
  projectedServiceDeltaPts?: number;
  projectedClusterDeltaPts?: number;
  triggerEvidence: string;
}

interface AHPValidationInfo {
  weights: {
    drift: number;
    fanout: number;
    throughput?: number;
    resource?: number;
    anomaly: number;
  };
  normalizedWeights?: {
    drift: number;
    fanout: number;
    throughput?: number;
    resource?: number;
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
  timestampMs?: number;
  timestamp?: number;
  timeSlot?: string;
  overallPScore: number;
  overallSScore?: number;
  overallOpScore?: number;
  driftHealthScore: number;
  fanOutHealthScore: number;
  throughputHealthScore?: number;
  resourceHealthScore?: number;
  anomalyHealthScore: number;
  scalingResponsivenessHealthScore?: number;
  resourceElasticityHealthScore?: number;
  scalingStabilityHealthScore?: number;
  apdexScore?: number;
  tierLevel?: number;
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
  scoreUpdateIntervalSec?: number;
  overallPScore: number;
  overallSScore?: number;
  overallOpScore?: number;
  maturityScore?: number;
  maturityTier: MaturityTierInfo;
  scalabilityMaturityTier?: MaturityTierInfo;
  opRubricRollup?: {
    overallOpScore: number;
    performancePts: number;
    performanceMaxPts: number;
    scalabilityPts: number;
    scalabilityMaxPts: number;
    totalOpPts: number;
    maxOpPts: number;
  };
  weights: {
    drift: number;
    fanout: number;
    throughput?: number;
    resource?: number;
    anomaly: number;
  };
  scalabilityWeights?: {
    scalingResponsiveness: number;
    resourceElasticity: number;
    scalingStability: number;
  };
  ahpValidation?: AHPValidationInfo;
  clusterSubScores: {
    driftHealthScore: number;
    fanOutHealthScore: number;
    throughputHealthScore?: number;
    resourceHealthScore?: number;
    anomalyHealthScore: number;
    avgDriftPenalty: number;
    avgFanOutPenalty: number;
    avgThroughputPenalty?: number;
    avgResourcePenalty?: number;
    avgAnomalyPenalty: number;
    avgApdexScore?: number;
    avgTailLatencyRatio?: number;
  };
  clusterScalabilitySubScores?: {
    scalingResponsivenessHealthScore: number;
    resourceElasticityHealthScore: number;
    scalingStabilityHealthScore: number;
    avgResponsivenessPenalty: number;
    avgElasticityPenalty: number;
    avgStabilityPenalty: number;
  };
  pScoreHistory?: PScoreHistoryPoint[];
  clusterAggregation?: {
    method?: string;
    activeServiceCount?: number;
    unweightedPScore?: number;
    unweightedSScore?: number;
    pCriticalCeilingApplied?: boolean;
    sCriticalCeilingApplied?: boolean;
    serviceWeights?: Record<string, number>;
  };
  serviceEvaluations: ServiceEvaluation[];
  recommendations: RecommendationItem[];
}

interface PairwiseJudgments5x5 {
  a12: number;
  a13: number;
  a14: number;
  a15: number;
  a23: number;
  a24: number;
  a25: number;
  a34: number;
  a35: number;
  a45: number;
}

interface WeightPreset extends PairwiseJudgments5x5 {
  id: string;
  label: string;
  drift: number;
  fanout: number;
  throughput: number;
  resource: number;
  anomaly: number;
  description: string;
}

type PerfTab = 'services' | 'recommendations' | 'advanced';

const SAATY_PAIR_LABELS: { key: keyof PairwiseJudgments5x5; label: string }[] = [
  { key: 'a12', label: 'a₁₂ (Drift vs. Fan-Out)' },
  { key: 'a13', label: 'a₁₃ (Drift vs. Throughput)' },
  { key: 'a14', label: 'a₁₄ (Drift vs. Resource)' },
  { key: 'a15', label: 'a₁₅ (Drift vs. ML Anomaly)' },
  { key: 'a23', label: 'a₂₃ (Fan-Out vs. Throughput)' },
  { key: 'a24', label: 'a₂₄ (Fan-Out vs. Resource)' },
  { key: 'a25', label: 'a₂₅ (Fan-Out vs. ML Anomaly)' },
  { key: 'a34', label: 'a₃₄ (Throughput vs. Resource)' },
  { key: 'a35', label: 'a₃₅ (Throughput vs. ML Anomaly)' },
  { key: 'a45', label: 'a₄₅ (Resource vs. ML Anomaly)' }
];

const SAATY_SCALE_OPTIONS: { value: number; label: string }[] = [
  { value: 0.2, label: '1/5 (0.20) — Strongly Inferior' },
  { value: 0.3333, label: '1/3 (0.33) — Moderately Inferior' },
  { value: 0.5, label: '1/2 (0.50) — Slightly Inferior' },
  { value: 0.6667, label: '2/3 (0.67) — Marginally Inferior' },
  { value: 1, label: '1 (1.00) — Equal Importance' },
  { value: 1.5, label: '3/2 (1.50) — Marginally Preferred' },
  { value: 2, label: '2 (2.00) — Slightly Preferred' },
  { value: 3, label: '3 (3.00) — Moderately Preferred' },
  { value: 5, label: '5 (5.00) — Strongly Preferred' },
  { value: 7, label: '7 (7.00) — Very Strongly Preferred' },
  { value: 9, label: '9 (9.00) — Extremely Preferred' }
];

const WEIGHT_PRESETS: WeightPreset[] = [
  {
    id: 'BALANCED',
    label: 'OP Standard 15% (4/3/3/2/3)',
    drift: 4 / 15,
    fanout: 3 / 15,
    throughput: 3 / 15,
    resource: 2 / 15,
    anomaly: 3 / 15,
    a12: 1.5,
    a13: 1.5,
    a14: 2,
    a15: 1.5,
    a23: 1,
    a24: 1.5,
    a25: 1,
    a34: 1.5,
    a35: 1,
    a45: 0.6667,
    description: 'Default 5-component OP rubric (Drift 4%, Fan-Out 3%, Throughput 3%, Resource 2%, ML Anomaly 3% = 15% Performance).'
  },
  {
    id: 'LATENCY_CRITICAL',
    label: 'Latency-SLA Critical (35/15/20/10/20)',
    drift: 0.35,
    fanout: 0.15,
    throughput: 0.20,
    resource: 0.10,
    anomaly: 0.20,
    a12: 2,
    a13: 2,
    a14: 3,
    a15: 2,
    a23: 0.6667,
    a24: 1.5,
    a25: 0.6667,
    a34: 2,
    a35: 1,
    a45: 0.5,
    description: 'Prioritizes P95 latency drift and throughput retention for strict SLA-bound payment & checkout pipelines.'
  },
  {
    id: 'CAPACITY_HEAVY',
    label: 'Throughput & Resource Heavy (20/15/30/20/15)',
    drift: 0.20,
    fanout: 0.15,
    throughput: 0.30,
    resource: 0.20,
    anomaly: 0.15,
    a12: 1.5,
    a13: 0.6667,
    a14: 1,
    a15: 1.5,
    a23: 0.5,
    a24: 0.6667,
    a25: 1,
    a34: 1.5,
    a35: 2,
    a45: 1.5,
    description: 'Prioritizes request processing capacity (RPS) and per-request CPU/memory efficiency for high-volume workloads.'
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
      tier: 'Level 3: Resilient & Tuned (Managed)',
      shortLabel: 'Level 3: Resilient & Tuned',
      summary: 'Healthy latency baselines with moderate synchronous fan-out couplings.'
    };
  }
  if (pScore >= 50) {
    return {
      level: 2,
      tier: 'Level 2: Developing (Reactive)',
      shortLabel: 'Level 2: Developing',
      summary: 'Noticeable call-tree amplification or latency drift requiring targeted caching or indexing.'
    };
  }
  return {
    level: 1,
    tier: 'Level 1: Foundational (Unoptimized / High Risk)',
    shortLabel: 'Level 1: Foundational',
    summary: 'Severe latency regression, deep synchronous N+1 fan-out, or active resource saturation.'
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
      evaluatedAt: Date.now(),
      evaluationLatencyMs: 11.8,
      overallPScore: 91.5,
      overallSScore: 94.0,
      overallOpScore: 92.9,
      maturityTier: classifyScoreToTier(91.5),
      scalabilityMaturityTier: classifyScoreToTier(94.0),
      weights: liveData?.weights || { drift: 4 / 15, fanout: 3 / 15, throughput: 3 / 15, resource: 2 / 15, anomaly: 3 / 15 },
      scalabilityWeights: liveData?.scalabilityWeights || { scalingResponsiveness: 0.35, resourceElasticity: 0.3, scalingStability: 0.35 },
      ahpValidation: liveData?.ahpValidation,
      clusterSubScores: {
        driftHealthScore: 95.0,
        fanOutHealthScore: 92.0,
        throughputHealthScore: 96.0,
        resourceHealthScore: 90.0,
        anomalyHealthScore: 100.0,
        avgDriftPenalty: 0.02,
        avgFanOutPenalty: 0.05,
        avgThroughputPenalty: 0.04,
        avgResourcePenalty: 0.10,
        avgAnomalyPenalty: 0.0,
        avgApdexScore: 0.995,
        avgTailLatencyRatio: 1.15
      },
      clusterScalabilitySubScores: {
        scalingResponsivenessHealthScore: 96.0,
        resourceElasticityHealthScore: 92.0,
        scalingStabilityHealthScore: 94.0,
        avgResponsivenessPenalty: 0.04,
        avgElasticityPenalty: 0.08,
        avgStabilityPenalty: 0.06
      },
      pScoreHistory: liveData?.pScoreHistory,
      recommendations: (liveData?.recommendations || []).slice(0, 2),
      serviceEvaluations: [
        {
          serviceId: 'order-service-1',
          hasTelemetry: true,
          pScore: 91.8,
          sScore: 94.0,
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
          sScore: 95.0,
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
          sScore: 93.0,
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
      evaluatedAt: Date.now(),
      evaluationLatencyMs: 48.6,
      overallPScore: 63.8,
      overallSScore: 68.5,
      overallOpScore: 66.5,
      maturityTier: classifyScoreToTier(63.8),
      scalabilityMaturityTier: classifyScoreToTier(68.5),
      weights: liveData?.weights || { drift: 4 / 15, fanout: 3 / 15, throughput: 3 / 15, resource: 2 / 15, anomaly: 3 / 15 },
      scalabilityWeights: liveData?.scalabilityWeights || { scalingResponsiveness: 0.35, resourceElasticity: 0.3, scalingStability: 0.35 },
      ahpValidation: liveData?.ahpValidation,
      clusterSubScores: {
        driftHealthScore: 62.0,
        fanOutHealthScore: 55.0,
        throughputHealthScore: 64.0,
        resourceHealthScore: 58.0,
        anomalyHealthScore: 88.0,
        avgDriftPenalty: 0.38,
        avgFanOutPenalty: 0.45,
        avgThroughputPenalty: 0.36,
        avgResourcePenalty: 0.42,
        avgAnomalyPenalty: 0.12,
        avgApdexScore: 0.81,
        avgTailLatencyRatio: 2.38
      },
      clusterScalabilitySubScores: {
        scalingResponsivenessHealthScore: 72.0,
        resourceElasticityHealthScore: 64.0,
        scalingStabilityHealthScore: 69.0,
        avgResponsivenessPenalty: 0.28,
        avgElasticityPenalty: 0.36,
        avgStabilityPenalty: 0.31
      },
      pScoreHistory: liveData?.pScoreHistory,
      recommendations: liveData?.recommendations || [],
      serviceEvaluations: [
        {
          serviceId: 'order-service-1',
          hasTelemetry: true,
          pScore: 61.5,
          sScore: 66.0,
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
          sScore: 71.0,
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
      evaluatedAt: Date.now(),
      evaluationLatencyMs: 18.0,
      overallPScore: 78.4,
      overallSScore: 74.0,
      overallOpScore: 75.9,
      maturityTier: classifyScoreToTier(78.4),
      scalabilityMaturityTier: classifyScoreToTier(74.0),
      weights: liveData?.weights || { drift: 4 / 15, fanout: 3 / 15, throughput: 3 / 15, resource: 2 / 15, anomaly: 3 / 15 },
      scalabilityWeights: liveData?.scalabilityWeights || { scalingResponsiveness: 0.35, resourceElasticity: 0.3, scalingStability: 0.35 },
      ahpValidation: liveData?.ahpValidation,
      clusterSubScores: {
        driftHealthScore: 85.0,
        fanOutHealthScore: 85.0,
        throughputHealthScore: 88.0,
        resourceHealthScore: 76.0,
        anomalyHealthScore: 100.0,
        avgDriftPenalty: 0.15,
        avgFanOutPenalty: 0.15,
        avgThroughputPenalty: 0.12,
        avgResourcePenalty: 0.24,
        avgAnomalyPenalty: 0.0,
        avgApdexScore: 0.96,
        avgTailLatencyRatio: 1.35
      },
      clusterScalabilitySubScores: {
        scalingResponsivenessHealthScore: 70.0,
        resourceElasticityHealthScore: 76.0,
        scalingStabilityHealthScore: 76.0,
        avgResponsivenessPenalty: 0.30,
        avgElasticityPenalty: 0.24,
        avgStabilityPenalty: 0.24
      },
      pScoreHistory: liveData?.pScoreHistory,
      recommendations: liveData?.recommendations || [],
      serviceEvaluations: [
        {
          serviceId: 'order-service-1',
          hasTelemetry: true,
          pScore: 78.4,
          sScore: 74.0,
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
      evaluatedAt: Date.now(),
      evaluationLatencyMs: 22.4,
      overallPScore: 38.2,
      overallSScore: 36.5,
      overallOpScore: 37.2,
      maturityTier: classifyScoreToTier(38.2),
      scalabilityMaturityTier: classifyScoreToTier(36.5),
      weights: liveData?.weights || { drift: 4 / 15, fanout: 3 / 15, throughput: 3 / 15, resource: 2 / 15, anomaly: 3 / 15 },
      scalabilityWeights: liveData?.scalabilityWeights || { scalingResponsiveness: 0.35, resourceElasticity: 0.3, scalingStability: 0.35 },
      ahpValidation: liveData?.ahpValidation,
      clusterSubScores: {
        driftHealthScore: 35.0,
        fanOutHealthScore: 42.0,
        throughputHealthScore: 45.0,
        resourceHealthScore: 22.0,
        anomalyHealthScore: 28.0,
        avgDriftPenalty: 0.65,
        avgFanOutPenalty: 0.58,
        avgThroughputPenalty: 0.55,
        avgResourcePenalty: 0.78,
        avgAnomalyPenalty: 0.72,
        avgApdexScore: 0.54,
        avgTailLatencyRatio: 3.25
      },
      clusterScalabilitySubScores: {
        scalingResponsivenessHealthScore: 32.0,
        resourceElasticityHealthScore: 35.0,
        scalingStabilityHealthScore: 42.0,
        avgResponsivenessPenalty: 0.68,
        avgElasticityPenalty: 0.65,
        avgStabilityPenalty: 0.58
      },
      pScoreHistory: liveData?.pScoreHistory,
      recommendations: liveData?.recommendations || [],
      serviceEvaluations: [
        {
          serviceId: 'order-service-1',
          hasTelemetry: true,
          pScore: 34.8,
          sScore: 34.0,
          gateApplied: true,
          scalabilityGateApplied: true,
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
          sScore: 39.0,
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
  const [pairwiseJudgments, setPairwiseJudgments] = useState<PairwiseJudgments5x5>({
    a12: WEIGHT_PRESETS[0].a12,
    a13: WEIGHT_PRESETS[0].a13,
    a14: WEIGHT_PRESETS[0].a14,
    a15: WEIGHT_PRESETS[0].a15,
    a23: WEIGHT_PRESETS[0].a23,
    a24: WEIGHT_PRESETS[0].a24,
    a25: WEIGHT_PRESETS[0].a25,
    a34: WEIGHT_PRESETS[0].a34,
    a35: WEIGHT_PRESETS[0].a35,
    a45: WEIGHT_PRESETS[0].a45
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

  const fetchCompositePScore = useCallback(async (forceRefresh = false) => {
    setIsRefreshing(true);
    try {
      const collected = TelemetryService.getCollectedServices();
      const activeFromStore = TelemetryService.getActiveService();
      if (activeFromStore && !collected.includes(activeFromStore)) {
        collected.push(activeFromStore);
      }
      let qs = `?w_drift=${activePreset.drift.toFixed(4)}&w_fanout=${activePreset.fanout.toFixed(4)}&w_throughput=${activePreset.throughput.toFixed(4)}&w_resource=${activePreset.resource.toFixed(4)}&w_anomaly=${activePreset.anomaly.toFixed(4)}`;
      if (collected.length > 0) {
        qs += `&services=${encodeURIComponent(collected.join(','))}`;
      }
      if (useCustomPairwise) {
        const pairParams = SAATY_PAIR_LABELS.map(
          ({ key }) => `${key}=${pairwiseJudgments[key]}`
        ).join('&');
        qs += `&${pairParams}`;
      }
      if (forceRefresh) {
        qs += '&force=true';
      }
      const urls = [`/api/anomaly/pscore/evaluate${qs}`];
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
    fetchCompositePScore(false);
    const interval = setInterval(() => fetchCompositePScore(false), 60_000);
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
    const baseSScore = activeData?.overallSScore ?? 0;
    const allRecs = activeData?.recommendations || [];
    const activeSimulatedRecs = allRecs.filter((r) =>
      simulatedRecIds.includes(r.id || `${r.serviceId}-${r.ruleId}`)
    );

    const isScalabilityRec = (r: RecommendationItem) =>
      r.category.startsWith('SCALING_') || r.category === 'RESOURCE_ELASTICITY';

    const serviceDeltaMap: Record<string, number> = {};
    const serviceScaleDeltaMap: Record<string, number> = {};
    const simulatedCategoriesByService: Record<string, Set<string>> = {};

    for (const r of activeSimulatedRecs) {
      const delta = r.projectedServiceDeltaPts ?? 4.0;
      if (!simulatedCategoriesByService[r.serviceId]) {
        simulatedCategoriesByService[r.serviceId] = new Set();
      }
      simulatedCategoriesByService[r.serviceId].add(r.category);
      if (isScalabilityRec(r)) {
        serviceScaleDeltaMap[r.serviceId] = (serviceScaleDeltaMap[r.serviceId] || 0) + delta;
      } else {
        serviceDeltaMap[r.serviceId] = (serviceDeltaMap[r.serviceId] || 0) + delta;
      }
    }

    const evals = (activeData?.serviceEvaluations || []).filter((e) => e.hasTelemetry);
    const backendWeights = activeData?.clusterAggregation?.serviceWeights;
    const rawWeights = evals.map((ev) => {
      const w = backendWeights?.[ev.serviceId];
      return typeof w === 'number' && w > 0 ? w : 1 / Math.max(1, evals.length);
    });
    const weightSum = rawWeights.reduce((acc, w) => acc + w, 0) || 1;
    const normWeights = rawWeights.map((w) => w / weightSum);

    const CRITICAL_GATE_THRESHOLD = 0.8;
    const CRITICAL_GATE_CAP = 50.0;

    let weightedProjectedP = 0;
    let weightedProjectedS = 0;
    let hasCriticalPFailure = false;
    let hasCriticalSFailure = false;

    evals.forEach((ev, idx) => {
      const cats = simulatedCategoriesByService[ev.serviceId] || new Set<string>();
      const pGain = serviceDeltaMap[ev.serviceId] || 0;
      const sGain = serviceScaleDeltaMap[ev.serviceId] || 0;

      // Mirror backend Critical Component Gate (>= 0.80 -> cap 50.0) unless the blocking component's fix is simulated
      const unaddressedPCritical =
        (ev.signals.driftScore >= CRITICAL_GATE_THRESHOLD && !cats.has('DATABASE_INDEXING')) ||
        (ev.signals.fanOutScore >= CRITICAL_GATE_THRESHOLD && !cats.has('REDIS_CACHING')) ||
        ((ev.signals.throughputScore ?? 0) >= CRITICAL_GATE_THRESHOLD && !cats.has('THROUGHPUT_OPTIMIZATION')) ||
        ((ev.signals.resourceScore ?? 0) >= CRITICAL_GATE_THRESHOLD && !cats.has('RESOURCE_EFFICIENCY')) ||
        (ev.signals.anomalyScore >= CRITICAL_GATE_THRESHOLD && !cats.has('CONTAINER_BASE_IMAGE'));

      const unaddressedSCritical =
        ((ev.signals.scalingResponsivenessScore ?? 0) >= CRITICAL_GATE_THRESHOLD && !cats.has('SCALING_RESPONSIVENESS')) ||
        ((ev.signals.resourceElasticityScore ?? 0) >= CRITICAL_GATE_THRESHOLD && !cats.has('RESOURCE_ELASTICITY')) ||
        ((ev.signals.scalingStabilityScore ?? 0) >= CRITICAL_GATE_THRESHOLD && !cats.has('SCALING_STABILITY'));

      let projP = Math.min(100, ev.pScore + pGain);
      if (unaddressedPCritical || (ev.gateApplied && pGain === 0)) {
        projP = Math.min(projP, CRITICAL_GATE_CAP);
      }

      let projS = Math.min(100, (ev.sScore ?? baseSScore) + sGain);
      if (unaddressedSCritical || (ev.scalabilityGateApplied && sGain === 0)) {
        projS = Math.min(projS, CRITICAL_GATE_CAP);
      }

      const w = normWeights[idx];
      if (evals.length > 1 && w >= 0.25) {
        if (projP < 50.0 || unaddressedPCritical) hasCriticalPFailure = true;
        if (projS < 50.0 || unaddressedSCritical) hasCriticalSFailure = true;
      }

      weightedProjectedP += projP * w;
      weightedProjectedS += projS * w;
    });

    // Mirror backend cluster critical-service degradation ceiling (cap at 69.9 if a >=25%-weight service stays < 50)
    if (hasCriticalPFailure && weightedProjectedP >= 70.0) {
      weightedProjectedP = 69.9;
    }
    if (hasCriticalSFailure && weightedProjectedS >= 70.0) {
      weightedProjectedS = 69.9;
    }

    const projectedOverallScore =
      evals.length > 0 ? Math.min(100, Math.round(weightedProjectedP * 10) / 10) : baseScore;
    const projectedOverallSScore =
      evals.length > 0 ? Math.min(100, Math.round(weightedProjectedS * 10) / 10) : baseSScore;
    const totalClusterGain = Math.max(0, Math.round((projectedOverallScore - baseScore) * 10) / 10);
    const totalClusterSGain = Math.max(0, Math.round((projectedOverallSScore - baseSScore) * 10) / 10);
    const projectedTier = classifyScoreToTier(projectedOverallScore);

    return {
      isSimulating: activeSimulatedRecs.length > 0,
      simulatedCount: activeSimulatedRecs.length,
      baseScore,
      baseSScore,
      projectedOverallScore,
      projectedOverallSScore,
      totalClusterGain,
      totalClusterSGain,
      projectedTier,
      serviceDeltaMap,
      serviceScaleDeltaMap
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
    activeData?.ahpValidation?.randomIndex ?? activeData?.ahpValidation?.randomIndexRI ?? 1.12;
  const isAhpConsistent = activeData?.ahpValidation?.isConsistent ?? crValue < 0.1;

  const getTierBadgeColor = (level?: number) => {
    switch (level) {
      case 4:
        return 'border-emerald-500/35 bg-emerald-500/12 text-emerald-300';
      case 3:
        return 'border-sky-500/35 bg-sky-500/12 text-sky-300';
      case 2:
        return 'border-amber-500/35 bg-amber-500/12 text-amber-300';
      default:
        return 'border-rose-500/35 bg-rose-500/12 text-rose-300';
    }
  };

  const getCategoryBadge = (cat: RecommendationItem['category']) => {
    switch (cat) {
      case 'DATABASE_INDEXING':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-sky-500/12 border border-sky-500/30 px-3 py-1 font-mono text-[10px] font-semibold text-sky-300">
            <Database className="h-3 w-3" /> DB INDEXING
          </span>
        );
      case 'REDIS_CACHING':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/12 border border-emerald-500/30 px-3 py-1 font-mono text-[10px] font-semibold text-emerald-300">
            <Layers className="h-3 w-3" /> REDIS CACHING
          </span>
        );
      case 'CONTAINER_BASE_IMAGE':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/12 border border-amber-500/30 px-3 py-1 font-mono text-[10px] font-semibold text-amber-300">
            <Cpu className="h-3 w-3" /> CONTAINER &amp; HPA
          </span>
        );
      case 'THROUGHPUT_OPTIMIZATION':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/12 border border-emerald-500/30 px-3 py-1 font-mono text-[10px] font-semibold text-emerald-300">
            <Zap className="h-3 w-3" /> THROUGHPUT
          </span>
        );
      case 'RESOURCE_EFFICIENCY':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-violet-500/12 border border-violet-500/30 px-3 py-1 font-mono text-[10px] font-semibold text-violet-300">
            <Cpu className="h-3 w-3" /> RESOURCE EFF
          </span>
        );
      case 'SCALING_RESPONSIVENESS':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-sky-500/12 border border-sky-500/30 px-3 py-1 font-mono text-[10px] font-semibold text-sky-300">
            <Zap className="h-3 w-3" /> SCALING RESP
          </span>
        );
      case 'RESOURCE_ELASTICITY':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-cyan-500/12 border border-cyan-500/30 px-3 py-1 font-mono text-[10px] font-semibold text-cyan-300">
            <Maximize2 className="h-3 w-3" /> ELASTICITY
          </span>
        );
      case 'SCALING_STABILITY':
        return (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-indigo-500/12 border border-indigo-500/30 px-3 py-1 font-mono text-[10px] font-semibold text-indigo-300">
            <ShieldCheck className="h-3 w-3" /> SCALING STAB
          </span>
        );
    }
  };

  return (
    <PageContainer className="perf-editorial-page max-w-[1280px] px-5 sm:px-10 lg:px-12 py-8 sm:py-10 space-y-10">
      {/* Top Pipeline Navigation & Microservice Switcher */}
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
          fetchCompositePScore(true);
        }}
      />

      {/* Editorial Hero Feature Shell */}
      <section className="perf-shell p-7 sm:p-10 lg:p-12 space-y-8">
        <ShellBackdropArc />

        {/* Top Eyebrow & Pill Action Bar */}
        <div className="relative z-10 flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <span className="perf-eyebrow">Performance &amp; Scalability · P-Score &amp; S-Score Engine</span>
            <EditorialNodesDoodle />
            {!errorMsg && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-[11px] font-medium text-emerald-300">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                Live Telemetry · 15s Scrape / 1m Score
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => fetchCompositePScore(true)}
              disabled={isRefreshing}
              className="perf-pill-secondary px-4 py-2 text-xs"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin text-[#60A5FA]' : ''}`} />
              Refresh
            </button>

            <button
              type="button"
              onClick={() => setShowScenarios((v) => !v)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-4 py-2 text-xs font-medium transition-all ${
                showScenarios || activeScenario !== 'LIVE'
                  ? 'border-[#F5C451]/60 bg-[#F5C451]/15 text-[#F5C451]'
                  : 'border-white/[0.14] bg-[#141924]/80 text-zinc-300 hover:border-[#60A5FA]/40 hover:text-white'
              }`}
            >
              <Sliders className="h-3.5 w-3.5" />
              {activeScenario === 'LIVE' ? 'Demo Scenarios' : `Scenario: ${activeScenario}`}
            </button>

            <div className="relative">
              <button
                type="button"
                onClick={() => setShowReportsMenu((v) => !v)}
                className="perf-pill-primary px-5 py-2 text-xs"
              >
                <FileText className="h-3.5 w-3.5" />
                Reports &amp; Export
                <ChevronDown className="h-3.5 w-3.5" />
              </button>

              {showReportsMenu && (
                <div
                  onMouseLeave={() => setShowReportsMenu(false)}
                  className="absolute right-0 z-30 mt-2 w-60 rounded-[20px] border border-white/[0.12] bg-[#111622] p-2 shadow-[0_24px_56px_-12px_rgba(0,0,0,0.85)] space-y-1"
                >
                  <button
                    type="button"
                    onClick={() => {
                      setShowReportsMenu(false);
                      handleOpenReport();
                    }}
                    className="w-full flex items-center gap-2.5 rounded-xl px-3.5 py-2.5 text-left text-xs text-zinc-200 hover:bg-white/[0.06]"
                  >
                    <FileText className="h-3.5 w-3.5 text-[#60A5FA]" />
                    Executive Report Preview
                  </button>
                  <Link
                    to={`/reports/summary?service=${encodeURIComponent(focusServiceId)}&autoPrint=true`}
                    target="_blank"
                    onClick={() => setShowReportsMenu(false)}
                    className="flex items-center gap-2.5 rounded-xl px-3.5 py-2.5 text-xs text-emerald-300 hover:bg-white/[0.06]"
                  >
                    <FileText className="h-3.5 w-3.5" />
                    Summary PDF
                  </Link>
                  <Link
                    to={`/reports/technical?service=${encodeURIComponent(focusServiceId)}&autoPrint=true`}
                    target="_blank"
                    onClick={() => setShowReportsMenu(false)}
                    className="flex items-center gap-2.5 rounded-xl px-3.5 py-2.5 text-xs text-amber-300 hover:bg-white/[0.06]"
                  >
                    <FileText className="h-3.5 w-3.5" />
                    Technical Audit PDF
                  </Link>
                  <div className="my-1.5 border-t border-white/[0.08]" />
                  <a
                    href="/api/anomaly/export/research-benchmarks?format=csv"
                    download="pscore_research_benchmarks.csv"
                    onClick={() => setShowReportsMenu(false)}
                    className="flex items-center gap-2.5 rounded-xl px-3.5 py-2.5 text-xs text-sky-300 hover:bg-white/[0.06]"
                  >
                    <FileSpreadsheet className="h-3.5 w-3.5" />
                    Export Benchmarks (CSV)
                  </a>
                  <a
                    href="/api/anomaly/export/research-benchmarks?format=json"
                    download="pscore_research_benchmarks.json"
                    onClick={() => setShowReportsMenu(false)}
                    className="flex items-center gap-2.5 rounded-xl px-3.5 py-2.5 text-xs text-violet-300 hover:bg-white/[0.06]"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Export Benchmarks (JSON)
                  </a>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Main 12-Column Editorial Hero Grid */}
        <div className="relative z-10 grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center">
          {/* Left Editorial Headline & Verdict */}
          <div className="lg:col-span-7 space-y-6">
            <h1 className="text-3xl sm:text-4xl lg:text-[44px] font-medium tracking-[-0.03em] leading-[1.15] text-zinc-100">
              Measuring{' '}
              <EditorialHighlight accent="blue" underline="wave">
                performance
              </EditorialHighlight>
              ,<br className="hidden sm:inline" />
              <span className="inline-flex items-center gap-3 mt-1">
                <span className="inline-block h-4 w-4 rounded-full bg-[#F5C451] shrink-0 shadow-[0_0_16px_rgba(245,196,81,0.45)]" />
                <span>
                  speed &amp;{' '}
                  <EditorialHighlight accent="perf" underline="none">
                    efficiency
                  </EditorialHighlight>
                  .
                </span>
              </span>
            </h1>

            <p className="text-[15px] leading-[1.7] text-zinc-400 max-w-xl">
              Overall system speed and health score combining temporal latency trends, service call-tree connections, and real-time ML anomaly alerts.
            </p>

            {/* Maturity Tier & Live Verdict */}
            <div className="space-y-3 pt-1">
              <div className="flex flex-wrap items-center gap-3">
                {activeData?.maturityTier && (
                  <span
                    className={`inline-flex items-center rounded-full border px-4 py-1.5 font-mono text-xs font-semibold ${getTierBadgeColor(
                      activeData.maturityTier.level
                    )}`}
                  >
                    {activeData.maturityTier.tier}
                  </span>
                )}
                {lastUpdated && (
                  <span className="font-mono text-xs text-zinc-500">
                    Synced {lastUpdated.toLocaleTimeString()}
                  </span>
                )}
              </div>
              <p className="text-sm text-zinc-300 leading-relaxed max-w-xl">{heroVerdict}</p>
            </div>
          </div>

          {/* Right Elevated Composite P-Score & S-Score Card */}
          <div className="lg:col-span-5">
            <div className="perf-card p-6 sm:p-7 space-y-6">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <span className="perf-eyebrow">Operational Performance (35% OP)</span>
                  <div className="flex flex-wrap items-baseline gap-4 mt-2">
                    <div className="flex items-baseline gap-1.5">
                      <span className="text-[11px] font-mono uppercase text-zinc-400">P</span>
                      <span className="text-4xl font-bold font-mono tracking-tight text-[#FB923C]">
                        {isLoading || !activeData ? '--' : activeData.overallPScore.toFixed(1)}
                      </span>
                      <span className="text-xs font-mono text-zinc-500">/100</span>
                    </div>
                    <div className="h-6 w-px bg-white/[0.1]" />
                    <div className="flex items-baseline gap-1.5">
                      <span className="text-[11px] font-mono uppercase text-zinc-400">S</span>
                      <span className="text-4xl font-bold font-mono tracking-tight text-sky-400">
                        {isLoading || !activeData || activeData.overallSScore == null
                          ? '--'
                          : activeData.overallSScore.toFixed(1)}
                      </span>
                      <span className="text-xs font-mono text-zinc-500">/100</span>
                    </div>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[11px] text-zinc-400">
                    {activeData?.overallOpScore != null && (
                      <span>
                        Combined OP:{' '}
                        <strong className="text-emerald-400">{activeData.overallOpScore.toFixed(1)}/100</strong>
                      </span>
                    )}
                    {activeData?.maturityScore != null && (
                      <span>
                        1h Mean:{' '}
                        <strong className="text-zinc-200">{activeData.maturityScore.toFixed(1)}</strong>
                      </span>
                    )}
                  </div>
                  {simulationSummary.isSimulating && (
                    <span className="mt-2 inline-flex items-center rounded-full border border-emerald-500/35 bg-emerald-500/12 px-3 py-0.5 font-mono text-xs font-semibold text-emerald-300">
                      → {simulationSummary.projectedOverallScore.toFixed(1)} (+{simulationSummary.totalClusterGain.toFixed(1)})
                    </span>
                  )}
                </div>
                <div className="flex flex-col items-end gap-2">
                  <EditorialSparkle className="h-5 w-5" />
                  <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-3 py-1 font-mono text-[10px] text-zinc-400">
                    P 15% · S 20%
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3 font-mono">
                <div className="perf-inner-tile px-4 py-3">
                  <div className="text-[10px] uppercase tracking-wider text-zinc-500">Avg P95 Latency</div>
                  <div className="text-base font-bold text-zinc-100 mt-1">
                    {activeEvals.length > 0 ? `${avgLatency.toFixed(1)} ms` : '--'}
                  </div>
                </div>
                <div className="perf-inner-tile px-4 py-3">
                  <div className="text-[10px] uppercase tracking-wider text-zinc-500">Cluster Apdex</div>
                  <div className="text-base font-bold text-emerald-400 mt-1">
                    {avgApdex.toFixed(3)}
                  </div>
                </div>
                <div className="perf-inner-tile px-4 py-3">
                  <div className="text-[10px] uppercase tracking-wider text-zinc-500">Live Services</div>
                  <div className="text-base font-bold text-zinc-100 mt-1">
                    {activeEvals.length}
                  </div>
                </div>
                <div className="perf-inner-tile px-4 py-3">
                  <div className="text-[10px] uppercase tracking-wider text-zinc-500">Avg Memory</div>
                  <div className="text-base font-bold text-zinc-100 mt-1">
                    {activeEvals.length > 0 ? `${avgMemory.toFixed(0)} MB` : '--'}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Collapsible Scenario Injector */}
      {showScenarios && (
        <PerformanceScenarioInjector
          activeScenario={activeScenario}
          onSelectScenario={setActiveScenario}
          onRefreshLive={() => fetchCompositePScore(true)}
        />
      )}

      {/* Offline Banner */}
      {errorMsg && (
        <div className="rounded-[20px] border border-rose-500/30 bg-rose-500/[0.07] px-6 py-4 text-xs text-rose-200 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <XCircle className="h-4 w-4 text-rose-400 shrink-0" />
            <span>
              {errorMsg} Ensure <strong>pscore-performance-engine</strong> (:8000) is running.
            </span>
          </div>
          <button
            type="button"
            onClick={() => fetchCompositePScore(true)}
            className="rounded-full border border-rose-500/40 bg-rose-500/15 px-4 py-1.5 text-rose-200 hover:bg-rose-500/25 font-mono text-xs transition-colors"
          >
            Retry
          </button>
        </div>
      )}

      {/* Open Canvas Band: 5 Sub-Engine Health Cards */}
      <section className="space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-1.5">
            <span className="perf-eyebrow">5 Performance Sub-Components (15% OP Rubric)</span>
            <h2 className="text-2xl sm:text-3xl font-medium tracking-[-0.02em] text-zinc-100">
              Five pillars of{' '}
              <EditorialHighlight accent="blue" underline="oval">
                performance
              </EditorialHighlight>
            </h2>
          </div>
          <p className="text-sm text-zinc-400 max-w-md leading-relaxed">
            Drift (4%), Fan-Out (3%), Throughput Efficiency (3%), Resource Efficiency (2%), and ML Anomaly (3%) combine into the composite P-Score.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-5">
          {/* Sub-Engine 1: Latency Drift */}
          <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-5">
            <div className="flex items-start justify-between">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-sky-500/25 bg-sky-500/10 text-sky-400">
                <TrendingUp className="h-4 w-4" />
              </div>
              <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 font-mono text-[10px] text-zinc-400">
                {Math.round((activeData?.weights?.drift ?? 4 / 15) * 100)}% Wt
              </span>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-serif-editorial text-lg font-semibold text-zinc-100">Latency Drift</h3>
              <p className="text-[11px] text-zinc-400 leading-relaxed">Historical P95 degradation vs baseline (4% OP).</p>
            </div>
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-xl font-bold text-sky-400">
                  {activeData?.clusterSubScores?.driftHealthScore ?? 100}
                  <span className="text-[11px] font-normal text-zinc-500">/100</span>
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  P {(activeData?.clusterSubScores?.avgDriftPenalty ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                <div className="h-full rounded-full bg-sky-400 transition-all duration-500" style={{ width: `${activeData?.clusterSubScores?.driftHealthScore ?? 100}%` }} />
              </div>
              <div className="pt-2 border-t border-white/[0.07] flex justify-end">
                <Link to="/dimensions/performance/drift" className="inline-flex items-center gap-1 text-[11px] font-semibold text-sky-400 hover:text-[#F5C451] transition-colors">
                  Inspect <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </div>

          {/* Sub-Engine 2: Call-Tree Fan-Out */}
          <div className="perf-card perf-card-lift-perf p-5 flex flex-col justify-between gap-5">
            <div className="flex items-start justify-between">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-[#FB923C]/25 bg-[#FB923C]/10 text-[#FB923C]">
                <GitBranch className="h-4 w-4" />
              </div>
              <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 font-mono text-[10px] text-zinc-400">
                {Math.round((activeData?.weights?.fanout ?? 3 / 15) * 100)}% Wt
              </span>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-serif-editorial text-lg font-semibold text-zinc-100">Call-Tree Fan-Out</h3>
              <p className="text-[11px] text-zinc-400 leading-relaxed">Inter-service depth, N+1 calls &amp; gateway attenuation (3% OP).</p>
            </div>
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-xl font-bold text-[#FB923C]">
                  {activeData?.clusterSubScores?.fanOutHealthScore ?? 100}
                  <span className="text-[11px] font-normal text-zinc-500">/100</span>
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  P {(activeData?.clusterSubScores?.avgFanOutPenalty ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                <div className="h-full rounded-full bg-[#FB923C] transition-all duration-500" style={{ width: `${activeData?.clusterSubScores?.fanOutHealthScore ?? 100}%` }} />
              </div>
              <div className="pt-2 border-t border-white/[0.07] flex justify-end">
                <Link to="/dimensions/performance/fanout" className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#FB923C] hover:text-[#F5C451] transition-colors">
                  Inspect <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </div>

          {/* Sub-Engine 3: Throughput Efficiency */}
          <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-5">
            <div className="flex items-start justify-between">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-emerald-500/25 bg-emerald-500/10 text-emerald-400">
                <Activity className="h-4 w-4" />
              </div>
              <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 font-mono text-[10px] text-zinc-400">
                {Math.round((activeData?.weights?.throughput ?? 3 / 15) * 100)}% Wt
              </span>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-serif-editorial text-lg font-semibold text-zinc-100">Throughput Eff.</h3>
              <p className="text-[11px] text-zinc-400 leading-relaxed">Successful RPS capacity retention under load (3% OP).</p>
            </div>
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-xl font-bold text-emerald-400">
                  {activeData?.clusterSubScores?.throughputHealthScore ?? 100}
                  <span className="text-[11px] font-normal text-zinc-500">/100</span>
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  P {(activeData?.clusterSubScores?.avgThroughputPenalty ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                <div className="h-full rounded-full bg-emerald-400 transition-all duration-500" style={{ width: `${activeData?.clusterSubScores?.throughputHealthScore ?? 100}%` }} />
              </div>
              <div className="pt-2 border-t border-white/[0.07] flex justify-end">
                <Link to="/dimensions/performance/calculation" className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-400 hover:text-[#F5C451] transition-colors">
                  Formula <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </div>

          {/* Sub-Engine 4: Resource Efficiency */}
          <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-5">
            <div className="flex items-start justify-between">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-violet-500/25 bg-violet-500/10 text-violet-400">
                <Cpu className="h-4 w-4" />
              </div>
              <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 font-mono text-[10px] text-zinc-400">
                {Math.round((activeData?.weights?.resource ?? 2 / 15) * 100)}% Wt
              </span>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-serif-editorial text-lg font-semibold text-zinc-100">Resource Eff.</h3>
              <p className="text-[11px] text-zinc-400 leading-relaxed">CPU &amp; RAM utilization normalized per request (2% OP).</p>
            </div>
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-xl font-bold text-violet-400">
                  {activeData?.clusterSubScores?.resourceHealthScore ?? 100}
                  <span className="text-[11px] font-normal text-zinc-500">/100</span>
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  P {(activeData?.clusterSubScores?.avgResourcePenalty ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                <div className="h-full rounded-full bg-violet-400 transition-all duration-500" style={{ width: `${activeData?.clusterSubScores?.resourceHealthScore ?? 100}%` }} />
              </div>
              <div className="pt-2 border-t border-white/[0.07] flex justify-end">
                <Link to="/dimensions/performance/calculation" className="inline-flex items-center gap-1 text-[11px] font-semibold text-violet-400 hover:text-[#F5C451] transition-colors">
                  Formula <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </div>

          {/* Sub-Engine 5: ML Anomaly */}
          <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-5">
            <div className="flex items-start justify-between">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-[#F5C451]/25 bg-[#F5C451]/10 text-[#F5C451]">
                <Sparkles className="h-4 w-4" />
              </div>
              <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 font-mono text-[10px] text-zinc-400">
                {Math.round((activeData?.weights?.anomaly ?? 3 / 15) * 100)}% Wt
              </span>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-serif-editorial text-lg font-semibold text-zinc-100">ML Anomaly</h3>
              <p className="text-[11px] text-zinc-400 leading-relaxed">Isolation Forest outliers with 90s warmup filter (3% OP).</p>
            </div>
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-xl font-bold text-[#F5C451]">
                  {activeData?.clusterSubScores?.anomalyHealthScore ?? 100}
                  <span className="text-[11px] font-normal text-zinc-500">/100</span>
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  P {(activeData?.clusterSubScores?.avgAnomalyPenalty ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                <div className="h-full rounded-full bg-[#F5C451] transition-all duration-500" style={{ width: `${activeData?.clusterSubScores?.anomalyHealthScore ?? 100}%` }} />
              </div>
              <div className="pt-2 border-t border-white/[0.07] flex justify-end">
                <Link to="/dimensions/performance/anomaly" className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#F5C451] hover:text-[#60A5FA] transition-colors">
                  Inspect <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Open Canvas Band: 3 Scalability Sub-Engine Health Cards (20% OP Rubric · S-Score) */}
      <section className="space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-1.5">
            <span className="perf-eyebrow text-sky-400">3 Scalability Sub-Components (20% OP Rubric · S-Score)</span>
            <h2 className="text-2xl sm:text-3xl font-medium tracking-[-0.02em] text-zinc-100">
              Three pillars of{' '}
              <EditorialHighlight accent="blue" underline="wave">
                scalability
              </EditorialHighlight>
            </h2>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-sm text-zinc-400 max-w-md leading-relaxed">
              Scaling Responsiveness (7%), Resource Elasticity (6%), and Scaling Stability (7%) combine into the live S-Score ({activeData?.overallSScore != null ? `${activeData.overallSScore.toFixed(1)}/100` : '--'}).
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {/* S1: Scaling Responsiveness */}
          <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-5">
            <div className="flex items-start justify-between">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-sky-500/25 bg-sky-500/10 text-sky-400">
                <Zap className="h-4 w-4" />
              </div>
              <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 font-mono text-[10px] text-zinc-400">
                {Math.round((activeData?.scalabilityWeights?.scalingResponsiveness ?? 0.35) * 100)}% Wt
              </span>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-serif-editorial text-lg font-semibold text-zinc-100">Scaling Responsiveness</h3>
              <p className="text-[11px] text-zinc-400 leading-relaxed">HPA reaction speed, pod spin-up lag (15s–90s) &amp; stall detection (7% OP).</p>
            </div>
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-xl font-bold text-sky-400">
                  {activeData?.clusterScalabilitySubScores?.scalingResponsivenessHealthScore ?? 100}
                  <span className="text-[11px] font-normal text-zinc-500">/100</span>
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  P {(activeData?.clusterScalabilitySubScores?.avgResponsivenessPenalty ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                <div
                  className="h-full rounded-full bg-sky-400 transition-all duration-500"
                  style={{ width: `${activeData?.clusterScalabilitySubScores?.scalingResponsivenessHealthScore ?? 100}%` }}
                />
              </div>
              <div className="pt-2 border-t border-white/[0.07] flex justify-end">
                <Link to="/dimensions/performance/calculation" className="inline-flex items-center gap-1 text-[11px] font-semibold text-sky-400 hover:text-[#F5C451] transition-colors">
                  Formula <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </div>

          {/* S2: Resource Elasticity */}
          <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-5">
            <div className="flex items-start justify-between">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-cyan-500/25 bg-cyan-500/10 text-cyan-400">
                <Maximize2 className="h-4 w-4" />
              </div>
              <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 font-mono text-[10px] text-zinc-400">
                {Math.round((activeData?.scalabilityWeights?.resourceElasticity ?? 0.30) * 100)}% Wt
              </span>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-serif-editorial text-lg font-semibold text-zinc-100">Resource Elasticity</h3>
              <p className="text-[11px] text-zinc-400 leading-relaxed">Replica proportionality vs traffic growth &amp; headroom efficiency (6% OP).</p>
            </div>
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-xl font-bold text-cyan-400">
                  {activeData?.clusterScalabilitySubScores?.resourceElasticityHealthScore ?? 100}
                  <span className="text-[11px] font-normal text-zinc-500">/100</span>
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  P {(activeData?.clusterScalabilitySubScores?.avgElasticityPenalty ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                <div
                  className="h-full rounded-full bg-cyan-400 transition-all duration-500"
                  style={{ width: `${activeData?.clusterScalabilitySubScores?.resourceElasticityHealthScore ?? 100}%` }}
                />
              </div>
              <div className="pt-2 border-t border-white/[0.07] flex justify-end">
                <Link to="/dimensions/performance/calculation" className="inline-flex items-center gap-1 text-[11px] font-semibold text-cyan-400 hover:text-[#F5C451] transition-colors">
                  Formula <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </div>

          {/* S3: Scaling Stability */}
          <div className="perf-card perf-card-lift p-5 flex flex-col justify-between gap-5">
            <div className="flex items-start justify-between">
              <div className="flex h-10 w-10 items-center justify-center rounded-2xl border border-indigo-500/25 bg-indigo-500/10 text-indigo-400">
                <ShieldCheck className="h-4 w-4" />
              </div>
              <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-0.5 font-mono text-[10px] text-zinc-400">
                {Math.round((activeData?.scalabilityWeights?.scalingStability ?? 0.35) * 100)}% Wt
              </span>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-serif-editorial text-lg font-semibold text-zinc-100">Scaling Stability</h3>
              <p className="text-[11px] text-zinc-400 leading-relaxed">Pod thrashing/flapping oscillations &amp; HPA trigger churn resistance (7% OP).</p>
            </div>
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-xl font-bold text-indigo-400">
                  {activeData?.clusterScalabilitySubScores?.scalingStabilityHealthScore ?? 100}
                  <span className="text-[11px] font-normal text-zinc-500">/100</span>
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  P {(activeData?.clusterScalabilitySubScores?.avgStabilityPenalty ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                <div
                  className="h-full rounded-full bg-indigo-400 transition-all duration-500"
                  style={{ width: `${activeData?.clusterScalabilitySubScores?.scalingStabilityHealthScore ?? 100}%` }}
                />
              </div>
              <div className="pt-2 border-t border-white/[0.07] flex justify-end">
                <Link to="/dimensions/performance/calculation" className="inline-flex items-center gap-1 text-[11px] font-semibold text-indigo-400 hover:text-[#F5C451] transition-colors">
                  Formula <ArrowUpRight className="h-3 w-3" />
                </Link>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Workspace Band: Microservices, Optimizations & Advanced */}
      <section className="space-y-7">
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.08] pb-5">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setActiveTab('services')}
              className={`inline-flex items-center gap-2 rounded-full px-5 py-2.5 text-xs font-semibold transition-all ${
                activeTab === 'services'
                  ? 'bg-[#2563EB] text-white shadow-[0_8px_22px_-8px_rgba(37,99,235,0.65)]'
                  : 'border border-white/[0.08] bg-white/[0.025] text-zinc-400 hover:text-zinc-100 hover:bg-white/[0.05]'
              }`}
            >
              <Server className="h-3.5 w-3.5" />
              Microservices ({activeData?.serviceEvaluations?.length ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('recommendations')}
              className={`inline-flex items-center gap-2 rounded-full px-5 py-2.5 text-xs font-semibold transition-all ${
                activeTab === 'recommendations'
                  ? 'bg-[#2563EB] text-white shadow-[0_8px_22px_-8px_rgba(37,99,235,0.65)]'
                  : 'border border-white/[0.08] bg-white/[0.025] text-zinc-400 hover:text-zinc-100 hover:bg-white/[0.05]'
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Optimizations ({filteredRecommendations.length})
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('advanced')}
              className={`inline-flex items-center gap-2 rounded-full px-5 py-2.5 text-xs font-semibold transition-all ${
                activeTab === 'advanced'
                  ? 'bg-[#2563EB] text-white shadow-[0_8px_22px_-8px_rgba(37,99,235,0.65)]'
                  : 'border border-white/[0.08] bg-white/[0.025] text-zinc-400 hover:text-zinc-100 hover:bg-white/[0.05]'
              }`}
            >
              <Scale className="h-3.5 w-3.5" />
              Advanced (AHP &amp; SRE)
            </button>
          </div>

          {/* Service Filter Pills */}
          {activeTab !== 'advanced' && (activeData?.serviceEvaluations?.length ?? 0) > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setSelectedServiceFilter('ALL')}
                className={`rounded-full border px-3.5 py-1.5 font-mono text-xs transition-colors ${
                  selectedServiceFilter === 'ALL'
                    ? 'border-[#F5C451]/60 bg-[#F5C451]/15 text-[#F5C451] font-semibold'
                    : 'border-white/[0.09] bg-white/[0.02] text-zinc-400 hover:text-zinc-100'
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
                  className={`rounded-full border px-3.5 py-1.5 font-mono text-xs transition-colors ${
                    selectedServiceFilter === s.serviceId
                      ? 'border-[#F5C451]/60 bg-[#F5C451]/15 text-[#F5C451] font-semibold'
                      : 'border-white/[0.09] bg-white/[0.02] text-zinc-400 hover:text-zinc-100'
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
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {(activeData?.serviceEvaluations || [])
              .filter((s) => selectedServiceFilter === 'ALL' || s.serviceId === selectedServiceFilter)
              .map((svc) => {
                const simDelta = simulationSummary.serviceDeltaMap[svc.serviceId] || 0;
                const projectedSvcScore = Math.min(100, svc.pScore + simDelta);
                const driver = svc.signals.featureAttributions?.dominantDriver;

                return (
                  <div key={svc.serviceId} className="perf-card perf-card-lift p-6 sm:p-7 space-y-5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2.5">
                          <span className="font-mono text-base font-bold text-zinc-100">
                            {svc.serviceId}
                          </span>
                          {svc.hasTelemetry ? (
                            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                              <CheckCircle2 className="h-3 w-3" /> Live
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/30 bg-rose-500/10 px-2.5 py-0.5 text-[11px] font-medium text-rose-300">
                              <XCircle className="h-3 w-3" /> Offline
                            </span>
                          )}
                          {svc.signals.isApiGateway && (
                            <span className="rounded-full bg-sky-500/12 border border-sky-500/30 px-2.5 py-0.5 font-mono text-[10px] text-sky-300">
                              Gateway
                            </span>
                          )}
                        </div>
                        <span
                          className={`inline-block rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-semibold ${getTierBadgeColor(
                            svc.maturityTier.level
                          )}`}
                        >
                          {svc.maturityTier.shortLabel}
                        </span>
                      </div>

                      <div className="text-right">
                        <div className="flex items-baseline justify-end gap-3 font-mono">
                          <div>
                            <span className="text-[10px] text-zinc-500 mr-1">P</span>
                            <span className="text-2xl font-bold text-[#FB923C]">
                              {svc.pScore.toFixed(1)}
                            </span>
                          </div>
                          {svc.sScore != null && (
                            <div>
                              <span className="text-[10px] text-zinc-500 mr-1">S</span>
                              <span className="text-2xl font-bold text-sky-400">
                                {svc.sScore.toFixed(1)}
                              </span>
                            </div>
                          )}
                        </div>
                        {svc.opScore != null && (
                          <div className="font-mono text-[10px] text-emerald-400 mt-0.5">
                            OP {svc.opScore.toFixed(1)}/100
                          </div>
                        )}
                        {simDelta > 0 && (
                          <span className="font-mono text-xs font-semibold text-emerald-400">
                            → {projectedSvcScore.toFixed(1)}
                          </span>
                        )}
                      </div>
                    </div>

                    {/* 5-Component Penalties */}
                    <div className="grid grid-cols-5 gap-2 perf-inner-tile px-3 py-3 font-mono text-[11px]">
                      <div>
                        <span className="text-zinc-500 block text-[10px]">Drift</span>
                        <strong className="text-sky-400">-{svc.penalties.driftPenaltyPts}</strong>
                      </div>
                      <div>
                        <span className="text-zinc-500 block text-[10px]">FanOut</span>
                        <strong className="text-[#FB923C]">-{svc.penalties.fanOutPenaltyPts}</strong>
                      </div>
                      <div>
                        <span className="text-zinc-500 block text-[10px]">Thru</span>
                        <strong className="text-emerald-400">-{svc.penalties.throughputPenaltyPts ?? 0}</strong>
                      </div>
                      <div>
                        <span className="text-zinc-500 block text-[10px]">Res</span>
                        <strong className="text-violet-400">-{svc.penalties.resourcePenaltyPts ?? 0}</strong>
                      </div>
                      <div>
                        <span className="text-zinc-500 block text-[10px]">ML</span>
                        <strong className="text-[#F5C451]">-{svc.penalties.anomalyPenaltyPts}</strong>
                      </div>
                    </div>

                    {/* Runtime Metrics & Driver */}
                    <div className="flex flex-wrap items-center justify-between gap-3 text-xs font-mono text-zinc-400">
                      <div className="flex flex-wrap items-center gap-4">
                        <span>P95 <strong className="text-zinc-100">{svc.rawMetrics.p95LatencyMs}ms</strong></span>
                        <span>Apdex <strong className="text-emerald-400">{svc.apdexAndTail?.apdexScore?.toFixed(2) ?? '0.99'}</strong></span>
                        <span>CPU {svc.rawMetrics.cpuUsageMillicores}m</span>
                        <span>RAM {svc.rawMetrics.memoryUsageMB}MB</span>
                        {svc.rawMetrics.podReplicaCount != null && (
                          <span>Replicas <strong className="text-sky-300">{svc.rawMetrics.podReplicaCount}</strong></span>
                        )}
                      </div>
                      {driver && (
                        <span className="text-[11px] text-zinc-500 truncate max-w-[220px]" title={driver}>
                          Driver: <strong className="text-zinc-300">{driver}</strong>
                        </span>
                      )}
                    </div>

                    {/* Airy Pill Actions */}
                    <div className="flex flex-wrap items-center justify-end gap-2 border-t border-white/[0.07] pt-4">
                      <button
                        type="button"
                        onClick={() => setSelectedTraceService(svc.serviceId)}
                        className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 px-3.5 py-1.5 text-xs font-medium text-sky-300 hover:bg-sky-500/20 transition-colors"
                      >
                        <GitBranch className="h-3.5 w-3.5" /> Trace
                      </button>
                      <Link
                        to={`/reports/summary?service=${encodeURIComponent(svc.serviceId)}&autoPrint=true`}
                        target="_blank"
                        className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 transition-colors"
                      >
                        <FileText className="h-3.5 w-3.5" /> Summary
                      </Link>
                      <Link
                        to={`/reports/technical?service=${encodeURIComponent(svc.serviceId)}&autoPrint=true`}
                        target="_blank"
                        className="inline-flex items-center gap-1.5 rounded-full border border-amber-400/30 bg-amber-400/10 px-3.5 py-1.5 text-xs font-medium text-amber-300 hover:bg-amber-400/20 transition-colors"
                      >
                        <FileText className="h-3.5 w-3.5" /> Technical
                      </Link>
                    </div>
                  </div>
                );
              })}
          </div>
        )}

        {/* TAB 2: OPTIMIZATIONS & SIMULATOR */}
        {activeTab === 'recommendations' && (
          <div className="space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <p className="text-sm text-zinc-400">
                Simulate architectural fixes or inspect copy-pasteable patches for detected bottlenecks.
              </p>
              <div className="flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  onClick={handleCaptureBaseline}
                  className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/35 bg-sky-500/12 px-4 py-2 text-xs font-medium text-sky-300 hover:bg-sky-500/20 transition-colors"
                >
                  <Camera className="h-3.5 w-3.5" /> Capture Baseline
                </button>
                <button
                  type="button"
                  onClick={simulateAllFixes}
                  className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/12 px-4 py-2 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 transition-colors"
                >
                  <Play className="h-3.5 w-3.5" /> Simulate All
                </button>
                {simulationSummary.isSimulating && (
                  <button
                    type="button"
                    onClick={resetSimulations}
                    className="perf-pill-secondary px-4 py-2 text-xs"
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> Reset
                  </button>
                )}
              </div>
            </div>

            {capturedBaseline && activeData && (
              <div className="rounded-[20px] border border-sky-500/30 bg-sky-500/[0.07] px-5 py-4 flex flex-wrap items-center justify-between gap-4">
                <div className="text-xs text-zinc-300 font-mono">
                  <strong className="text-sky-300">Baseline ({capturedBaseline.capturedAt}):</strong>{' '}
                  {capturedBaseline.overallPScore.toFixed(1)} → Live: {activeData.overallPScore.toFixed(1)} (
                  {activeData.overallPScore - capturedBaseline.overallPScore >= 0 ? '+' : ''}
                  {(activeData.overallPScore - capturedBaseline.overallPScore).toFixed(1)} pts)
                </div>
                <button
                  type="button"
                  onClick={() => setCapturedBaseline(null)}
                  className="rounded-full border border-white/15 bg-white/5 px-3 py-1 text-[11px] text-zinc-300 hover:text-white"
                >
                  Clear
                </button>
              </div>
            )}

            {simulationSummary.isSimulating && (
              <div className="rounded-[20px] border border-emerald-500/35 bg-emerald-500/[0.08] px-5 py-4 flex flex-wrap items-center justify-between gap-4 font-mono text-xs">
                <span className="text-emerald-300 font-semibold">
                  Projected ({simulationSummary.simulatedCount} fixes): P {simulationSummary.baseScore.toFixed(1)} → {simulationSummary.projectedOverallScore.toFixed(1)} (+{simulationSummary.totalClusterGain.toFixed(1)})
                  {simulationSummary.totalClusterSGain > 0 && (
                    <> · S {simulationSummary.baseSScore.toFixed(1)} → {simulationSummary.projectedOverallSScore.toFixed(1)} (+{simulationSummary.totalClusterSGain.toFixed(1)})</>
                  )}
                </span>
                <span
                  className={`rounded-full border px-3 py-1 font-semibold ${getTierBadgeColor(
                    simulationSummary.projectedTier.level
                  )}`}
                >
                  {simulationSummary.projectedTier.shortLabel}
                </span>
              </div>
            )}

            {filteredRecommendations.length === 0 ? (
              <div className="perf-card p-12 text-center text-sm text-zinc-400">
                No optimization recommendations triggered for the current selection.
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                {filteredRecommendations.map((rec, idx) => {
                  const recKey = rec.id || `${rec.serviceId}-${rec.ruleId}`;
                  const isSimulated = simulatedRecIds.includes(recKey);

                  return (
                    <div
                      key={`${recKey}-${idx}`}
                      className={`perf-card perf-card-lift p-6 sm:p-7 flex flex-col justify-between gap-5 ${
                        isSimulated ? 'border-emerald-500/50 bg-emerald-500/[0.06]' : ''
                      }`}
                    >
                      <div className="space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            {getCategoryBadge(rec.category)}
                            <span className="rounded-full bg-white/[0.04] px-3 py-1 font-mono text-[11px] font-medium text-zinc-200 border border-white/[0.09]">
                              {rec.serviceId}
                            </span>
                          </div>
                          <span
                            className={`rounded-full px-3 py-0.5 font-mono text-[10px] font-semibold ${
                              rec.impact === 'HIGH'
                                ? 'bg-rose-500/12 text-rose-300 border border-rose-500/30'
                                : 'bg-amber-500/12 text-amber-300 border border-amber-500/30'
                            }`}
                          >
                            {rec.impact} IMPACT
                          </span>
                        </div>
                        <h4 className="font-serif-editorial text-lg font-semibold text-zinc-100">
                          {rec.title}
                        </h4>
                        <p className="text-xs sm:text-[13px] leading-relaxed text-zinc-400">
                          {rec.description}
                        </p>
                      </div>

                      <div className="pt-4 border-t border-white/[0.07] flex flex-wrap items-center justify-between gap-3 font-mono text-xs">
                        <span className="rounded-full bg-emerald-500/12 border border-emerald-500/30 px-3 py-1 text-emerald-300 font-semibold">
                          {rec.expectedPScoreImprovement}
                        </span>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => setSelectedPatchRec(rec)}
                            className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/35 bg-sky-500/10 hover:bg-sky-500/20 px-3.5 py-1.5 text-xs font-medium text-sky-300 transition-colors"
                          >
                            <Code2 className="h-3.5 w-3.5" /> Patch
                          </button>
                          <button
                            type="button"
                            onClick={() => toggleSimulateRec(recKey)}
                            className={`rounded-full px-4 py-1.5 text-xs font-semibold border transition-all ${
                              isSimulated
                                ? 'border-emerald-400 bg-emerald-500 text-[#090B0F]'
                                : 'border-[#2563EB] bg-[#2563EB] text-white hover:bg-[#F5C451] hover:border-[#F5C451] hover:text-[#090B0F]'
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
          <div className="space-y-8">
            {/* AHP Weight Profile & Matrix */}
            <div className="perf-card p-6 sm:p-8 space-y-6">
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-white/[0.07] pb-5">
                <div className="space-y-1.5">
                  <span className="perf-eyebrow">Analytic Hierarchy Process</span>
                  <h3 className="text-xl font-medium tracking-tight text-zinc-100 flex items-center gap-2.5">
                    <Scale className="h-5 w-5 text-[#60A5FA]" />
                    <span>
                      Weight Profiles &amp;{' '}
                      <span className="font-serif-editorial font-semibold text-[#60A5FA]">Consistency</span> Validation
                    </span>
                  </h3>
                </div>
                <div className="flex flex-wrap items-center gap-2.5">
                  <span
                    className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1 font-mono text-xs font-semibold border ${
                      isAhpConsistent
                        ? 'bg-emerald-500/12 border-emerald-500/30 text-emerald-300'
                        : 'bg-rose-500/12 border-rose-500/30 text-rose-300'
                    }`}
                  >
                    {isAhpConsistent ? <CheckCircle2 className="h-3.5 w-3.5" /> : <AlertTriangle className="h-3.5 w-3.5" />}
                    CR = {crValue.toFixed(4)}
                  </span>
                  <Link
                    to="/dimensions/performance/calculation"
                    className="perf-pill-secondary px-4 py-1.5 font-mono text-xs"
                  >
                    <Calculator className="h-3.5 w-3.5 text-[#F5C451]" /> Formulas
                  </Link>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                {WEIGHT_PRESETS.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => {
                      setSelectedPresetId(preset.id);
                      setUseCustomPairwise(false);
                      setPairwiseJudgments({
                        a12: preset.a12,
                        a13: preset.a13,
                        a14: preset.a14,
                        a15: preset.a15,
                        a23: preset.a23,
                        a24: preset.a24,
                        a25: preset.a25,
                        a34: preset.a34,
                        a35: preset.a35,
                        a45: preset.a45
                      });
                    }}
                    className={`rounded-2xl border p-4 text-left transition-all ${
                      !useCustomPairwise && selectedPresetId === preset.id
                        ? 'border-[#60A5FA]/50 bg-[#2563EB]/12 text-zinc-100 shadow-[0_10px_28px_-14px_rgba(37,99,235,0.5)]'
                        : 'border-white/[0.08] bg-white/[0.02] text-zinc-400 hover:border-white/[0.18] hover:text-zinc-100'
                    }`}
                  >
                    <div className="font-mono text-xs font-bold text-[#FB923C]">
                      {Math.round(preset.drift * 100)}% · {Math.round(preset.fanout * 100)}% · {Math.round(preset.throughput * 100)}% · {Math.round(preset.resource * 100)}% · {Math.round(preset.anomaly * 100)}%
                    </div>
                    <div className="text-xs font-medium mt-1.5 text-zinc-200">{preset.label.split(' (')[0]}</div>
                  </button>
                ))}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 text-xs text-zinc-400">
                <span className="leading-relaxed max-w-2xl">{activePreset.description}</span>
                <button
                  type="button"
                  onClick={() => setUseCustomPairwise((prev) => !prev)}
                  className="perf-pill-secondary px-4 py-1.5 font-mono text-xs shrink-0"
                >
                  {useCustomPairwise ? 'Hide Custom Pairwise' : 'Customize Saaty 1–9'}
                </button>
              </div>

              {useCustomPairwise && (
                <div className="space-y-3 rounded-2xl border border-sky-500/25 bg-sky-500/[0.05] p-5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-sky-300">
                    <span>5×5 Upper-Triangular Pairwise Judgments (10 Pairs · RI = 1.12)</span>
                    <span className="text-zinc-400">Lower triangle auto-filled via reciprocity a_ji = 1/a_ij</span>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                    {SAATY_PAIR_LABELS.map(({ key, label }) => (
                      <div key={key}>
                        <label className="block font-mono text-[11px] text-zinc-400 mb-1.5">
                          {label}
                        </label>
                        <select
                          value={pairwiseJudgments[key]}
                          onChange={(e) =>
                            setPairwiseJudgments((p) => ({ ...p, [key]: parseFloat(e.target.value) }))
                          }
                          className="w-full rounded-xl border border-white/[0.12] bg-[#0B0F17] px-2.5 py-2 font-mono text-[11px] text-zinc-100"
                        >
                          {SAATY_SCALE_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>{opt.label}</option>
                          ))}
                        </select>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {activeData?.ahpValidation && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 font-mono text-xs">
                  <div className="perf-inner-tile p-4 overflow-x-auto">
                    <table className="w-full text-right">
                      <thead>
                        <tr className="text-zinc-500 border-b border-white/[0.07]">
                          <th className="text-left py-2">Signal</th>
                          {activeData.ahpValidation.pairwiseMatrix.map((_, cIdx) => {
                            const colLabels = activeData.ahpValidation!.pairwiseMatrix.length === 5
                              ? ['Drift', 'FanOut', 'Thru', 'Res', 'ML']
                              : ['Drift', 'FanOut', 'ML'];
                            return <th key={cIdx} className="py-2">{colLabels[cIdx] ?? `C${cIdx + 1}`}</th>;
                          })}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.05]">
                        {activeData.ahpValidation.pairwiseMatrix.map((row, rIdx) => {
                          const rowLabels = activeData.ahpValidation!.pairwiseMatrix.length === 5
                            ? ['Drift', 'FanOut', 'Thru', 'Res', 'ML']
                            : ['Drift', 'FanOut', 'ML'];
                          return (
                            <tr key={rIdx}>
                              <td className="text-left py-2 font-semibold text-zinc-300">
                                {rowLabels[rIdx] ?? `C${rIdx + 1}`}
                              </td>
                              {row.map((val, cIdx) => (
                                <td key={cIdx} className="py-2 text-zinc-100">{val.toFixed(2)}</td>
                              ))}
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  <div className="perf-inner-tile p-4 flex flex-col justify-between space-y-2.5">
                    <div className="flex justify-between">
                      <span className="text-zinc-500">λ_max</span>
                      <span className="text-zinc-100 font-bold">{activeData.ahpValidation.lambdaMax.toFixed(4)}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-zinc-500">CI / RI</span>
                      <span className="text-zinc-100">{ciValue.toFixed(4)} / {riValue}</span>
                    </div>
                    <div className="flex justify-between border-t border-white/[0.07] pt-2.5">
                      <span className="text-zinc-300 font-semibold">Consistency Ratio</span>
                      <span className={isAhpConsistent ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                        {crValue.toFixed(4)} ({isAhpConsistent ? 'Consistent' : 'Revise'})
                      </span>
                    </div>
                  </div>
                </div>
              )}

              {activeData?.pScoreHistory && activeData.pScoreHistory.length > 0 && (
                <div className="perf-inner-tile p-4 space-y-3">
                  <div className="flex items-center justify-between text-xs font-medium text-zinc-300">
                    <span>Recent Evaluation History</span>
                    <span className="font-mono text-[11px] text-zinc-500">
                      Last {Math.min(20, activeData.pScoreHistory.length)} runs
                    </span>
                  </div>
                  <div className="h-16 flex items-end gap-2 pt-1 border-b border-white/[0.07]">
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
                      const derivedTierLevel =
                        pt.tierLevel ??
                        (pt.overallPScore >= 85 ? 4 : pt.overallPScore >= 70 ? 3 : pt.overallPScore >= 50 ? 2 : 1);
                      const sScoreSuffix = pt.overallSScore != null ? ` | S-Score: ${pt.overallSScore.toFixed(1)}` : '';
                      const timeSuffix = pt.timeSlot ? ` @ ${pt.timeSlot}` : '';
                      return (
                        <div
                          key={`${pt.timestampMs ?? pt.timestamp ?? idx}-${idx}`}
                          className="flex-1 flex flex-col items-center"
                          title={`P-Score: ${pt.overallPScore.toFixed(1)}${sScoreSuffix} (Tier L${derivedTierLevel})${timeSuffix}`}
                        >
                          <div
                            className={`w-full rounded-t-md ${barColor}`}
                            style={{ height: `${(heightPct / 100) * 52}px` }}
                          />
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            {/* SRE Error Budget Burn Rate (Estimated Proxy) */}
            <ErrorBudgetBurnWidget
              sloTargetPct={99.9}
              avgLatencyMs={avgLatency}
              latencyThresholdMs={
                activeEvals.length > 0
                  ? activeEvals.reduce((sum, s) => sum + (s.normalizationProfile?.latencySloMs ?? 200), 0) / activeEvals.length
                  : 200.0
              }
              driftPenalty={activeData?.clusterSubScores?.avgDriftPenalty ?? 0}
              httpErrorRatePct={
                activeEvals.length > 0
                  ? (activeEvals.reduce((sum, s) => sum + (s.rawMetrics?.httpErrorRate ?? 0), 0) / activeEvals.length) * 100
                  : 0
              }
              activeServicesCount={activeEvals.length}
            />

            {/* Cross-Pillar Maturity */}
            <MultiPillarMaturityCard serviceId={focusServiceId} />
          </div>
        )}
      </section>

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
      {(() => {
        const traceTarget = (activeData?.serviceEvaluations || []).find(
          (s) => s.serviceId === selectedTraceService
        );
        return (
          <TraceWaterfallModal
            isOpen={Boolean(selectedTraceService)}
            onClose={() => setSelectedTraceService(null)}
            serviceId={selectedTraceService || ''}
            totalDurationMs={traceTarget?.rawMetrics?.p95LatencyMs}
            isApiGateway={traceTarget?.signals?.isApiGateway}
            executionPattern={traceTarget?.signals?.executionPattern}
          />
        );
      })()}
    </PageContainer>
  );
};
