import { ScoringWeights, ServiceSignals, PScoreEvaluationResult } from './types';
import { MaturityTierMapper } from './maturity_mapper';
import { evaluateGatedPenaltyScore, normalizeWeights } from './scoring_utils';

// 15% Performance rubric: Drift 4% + Fan-Out 3% + Throughput 3% + Resource 2% + Anomaly 3% = 15%
export const DEFAULT_PERFORMANCE_WEIGHTS: Required<ScoringWeights> = {
  latencyDriftWeight: parseFloat((4 / 15).toFixed(4)),
  fanOutWeight: parseFloat((3 / 15).toFixed(4)),
  throughputWeight: parseFloat((3 / 15).toFixed(4)),
  resourceWeight: parseFloat((2 / 15).toFixed(4)),
  anomalyWeight: parseFloat((3 / 15).toFixed(4)),
};

// TypeScript 5-component P-Score computation engine that calculates composite performance efficiency
// across latency drift, call-tree fan-out, throughput efficiency, resource efficiency, and ML anomalies.
export class PScoreEngineService {
  private readonly weights: Required<ScoringWeights>;
  private readonly gateThreshold: number;
  private readonly gateCap: number;

  // Initializes default or customized dimension weights (copied, never mutating caller input)
  // and validates/normalizes their sum to 1.0.
  constructor(
    weights: ScoringWeights = DEFAULT_PERFORMANCE_WEIGHTS,
    gateThreshold = 0.8,
    gateCap = 50
  ) {
    const fullWeights: Required<ScoringWeights> = {
      latencyDriftWeight: weights.latencyDriftWeight,
      fanOutWeight: weights.fanOutWeight,
      throughputWeight: weights.throughputWeight ?? 0,
      resourceWeight: weights.resourceWeight ?? 0,
      anomalyWeight: weights.anomalyWeight,
    };
    this.weights = normalizeWeights(fullWeights, 'performance');
    this.gateThreshold = gateThreshold;
    this.gateCap = gateCap;
  }

  // Calculates the final 0-100 P-Score from 5 input signals using: PScore = 100 * (1 - TotalPenalty),
  // applies the critical-component gate rule, assigns maturity tiers, and measures runtime overhead.
  public calculatePScore(signals: ServiceSignals): PScoreEvaluationResult {
    const startTime = performance.now();

    const { score: pScore, gateApplied, penaltyPts } = evaluateGatedPenaltyScore(
      [
        signals.driftScore,
        signals.fanOutScore,
        signals.throughputScore ?? 0,
        signals.resourceScore ?? 0,
        signals.anomalyScore,
      ],
      [
        this.weights.latencyDriftWeight,
        this.weights.fanOutWeight,
        this.weights.throughputWeight,
        this.weights.resourceWeight,
        this.weights.anomalyWeight,
      ],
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
        throughputContribution: penaltyPts[2],
        resourceContribution: penaltyPts[3],
        anomalyContribution: penaltyPts[4],
      },
      evaluationLatencyMs,
    };
  }
}
