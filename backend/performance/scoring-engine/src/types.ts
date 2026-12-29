export type MaturityTier = 'Initial' | 'Developing' | 'Mature' | 'Optimized';

// 15% Performance rubric normalized to 1.0:
// Drift 4% (4/15), Fan-Out 3% (3/15), Throughput 3% (3/15), Resource 2% (2/15), ML Anomaly 3% (3/15)
export interface ScoringWeights {
  latencyDriftWeight: number;       // Default 4/15 (~0.2667)
  fanOutWeight: number;             // Default 3/15 (0.2000)
  throughputWeight?: number;        // Default 3/15 (0.2000)
  resourceWeight?: number;          // Default 2/15 (~0.1333)
  anomalyWeight: number;            // Default 3/15 (0.2000)
}

export interface ServiceSignals {
  serviceId: string;
  driftScore: number;               // 0.0 (no drift) to 1.0 (severe drift)
  fanOutScore: number;              // 0.0 (optimal) to 1.0 (excessive fanout depth)
  throughputScore?: number;         // 0.0 (optimal RPS capacity) to 1.0 (severe throughput drop)
  resourceScore?: number;           // 0.0 (efficient CPU/RAM per req) to 1.0 (saturated/inefficient)
  anomalyScore: number;             // 0.0 (normal) to 1.0 (anomalous saturation)
}

export interface PScoreEvaluationResult {
  serviceId: string;
  timestamp: number;
  pScore: number; // Real-time 0.0 to 100.0
  maturityTier: MaturityTier;
  gateApplied: boolean;
  componentScores: {
    latencyDriftContribution: number;
    fanOutContribution: number;
    throughputContribution: number;
    resourceContribution: number;
    anomalyContribution: number;
  };
  evaluationLatencyMs: number; // Target < 5000 ms
}

// All signals are PENALTY-style 0..1 values: 0 = ideal, 1 = worst (same convention as P-Score signals).
// Aligned 1:1 with the Python live engine (pscore_engine.py) 20% Scalability Assessment Rubric:
// Scaling Responsiveness 7% (35%), Resource Elasticity 6% (30%), Scaling Stability 7% (35%).
export interface ScalabilitySignals {
  serviceId: string;
  scalingResponsivenessScore: number; // 7/20 (35%): pod spin-up lag, HPA reaction stall, no-HPA gap (0 good, 1 bad)
  resourceElasticityScore: number;    // 6/20 (30%): replica-to-traffic proportionality, headroom, static gap (0 good, 1 bad)
  scalingStabilityScore: number;      // 7/20 (35%): replica flapping/thrashing, HPA event churn (0 good, 1 bad)
}

export interface ScalabilityWeights {
  scalingResponsivenessWeight: number;
  resourceElasticityWeight: number;
  scalingStabilityWeight: number;
}

export interface SEvaluationResult {
  serviceId: string;
  timestamp: number;
  sScore: number; // 0-100
  maturityTier: MaturityTier;
  gateApplied: boolean;
  componentPenalties: {
    scalingResponsivenessPenaltyPts: number;
    resourceElasticityPenaltyPts: number;
    scalingStabilityPenaltyPts: number;
  };
  evaluationLatencyMs: number;
}

export interface PerfScaleRollup {
  serviceId: string;
  performancePts: number;  // 0..15
  scalabilityPts: number;  // 0..20
  totalPts: number;        // 0..35
  totalPercentOfDimension: number; // 0..100
}
