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
