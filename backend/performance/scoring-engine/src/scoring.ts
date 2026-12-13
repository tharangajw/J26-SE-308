import { ScoringWeights, ServiceSignals, PScoreEvaluationResult } from './types';
import { MaturityTierMapper } from './maturity_mapper';
import { evaluateGatedPenaltyScore, normalizeWeights } from './scoring_utils';

export const DEFAULT_PERFORMANCE_WEIGHTS: ScoringWeights = {
  latencyDriftWeight: 0.40,
  fanOutWeight: 0.40,
  anomalyWeight: 0.20,
};

// TypeScript P-Score computation engine that calculates composite performance efficiency
// by penalizing latency drift, call-tree fan-out amplification, and ML runtime anomalies.
export class PScoreEngineService {
  private readonly weights: ScoringWeights;
  private readonly gateThreshold: number;
  private readonly gateCap: number;

  // Initializes default or customized dimension weights (copied, never mutating caller input)
  // and validates/normalizes their sum to 1.0.
  constructor(
    weights: ScoringWeights = DEFAULT_PERFORMANCE_WEIGHTS,
    gateThreshold = 0.8,
    gateCap = 50
  ) {
    this.weights = normalizeWeights(weights, 'performance');
    this.gateThreshold = gateThreshold;
    this.gateCap = gateCap;
  }

  // Calculates the final 0-100 P-Score from input signals using: PScore = 100 * (1 - TotalPenalty),
  // applies the critical-component gate rule, assigns maturity tiers, and measures runtime overhead.
  public calculatePScore(signals: ServiceSignals): PScoreEvaluationResult {
    const startTime = performance.now();

    const { score: pScore, gateApplied, penaltyPts } = evaluateGatedPenaltyScore(
      [signals.driftScore, signals.fanOutScore, signals.anomalyScore],
      [this.weights.latencyDriftWeight, this.weights.fanOutWeight, this.weights.anomalyWeight],
      this.gateThreshold,
      this.gateCap
    );

    const maturityTier = MaturityTierMapper.mapScoreToTier(pScore);
    const evaluationLatencyMs = parseFloat((performance.now() - startTime).toFixed(2));

    return {
      serviceId: signals.serviceId,
      timestamp: Date.now(),
      pScore,
      maturityTier,
      gateApplied,
      componentScores: {
        latencyDriftContribution: penaltyPts[0],
        fanOutContribution: penaltyPts[1],
        anomalyContribution: penaltyPts[2],
      },
      evaluationLatencyMs,
    };
  }
}
