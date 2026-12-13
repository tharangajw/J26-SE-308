export type MaturityTier = 'Initial' | 'Developing' | 'Mature' | 'Optimized';

export interface ScoringWeights {
  latencyDriftWeight: number; // Default 0.40
  fanOutWeight: number;      // Default 0.40
  anomalyWeight: number;     // Default 0.20
}

export interface ServiceSignals {
  serviceId: string;
  driftScore: number;     // 0.0 (no drift) to 1.0 (severe drift)
  fanOutScore: number;    // 0.0 (optimal) to 1.0 (excessive fanout depth)
  anomalyScore: number;   // 0.0 (normal) to 1.0 (anomalous saturation)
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
    anomalyContribution: number;
  };
  evaluationLatencyMs: number; // Target < 5000 ms
}

// All signals are PENALTY-style 0..1 values: 0 = ideal, 1 = worst (same convention as P-Score signals).
export interface ScalabilitySignals {
  serviceId: string;
  elasticityScore: number;   // runtime: HPA reaction speed, replica spin-up lag, thrashing (0 good, 1 bad)
  statefulnessScore: number; // static: shared DB tables, in-memory session state (0 good, 1 bad)
  loadCapacityScore: number; // runtime: shortfall vs target peak RPS / saturation point (0 good, 1 bad)
}

export interface ScalabilityWeights {
  elasticityWeight: number;
  statefulnessWeight: number;
  loadCapacityWeight: number;
}

export interface SEvaluationResult {
  serviceId: string;
  timestamp: number;
  sScore: number; // 0-100
  maturityTier: MaturityTier;
  gateApplied: boolean;
  componentPenalties: {
    elasticityPenaltyPts: number;
    statefulnessPenaltyPts: number;
    loadCapacityPenaltyPts: number;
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
