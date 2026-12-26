import { MaturityTierMapper } from './maturity_mapper';
import { evaluateGatedPenaltyScore, normalizeWeights } from './scoring_utils';
import {
  PerfScaleRollup,
  ScalabilitySignals,
  ScalabilityWeights,
  SEvaluationResult,
} from './types';

// Rubric 20% = Independent scaling 7 + Stateless/DB-per-service 6 + Load handling 7 => 0.35 / 0.30 / 0.35
export const DEFAULT_SCALABILITY_WEIGHTS: ScalabilityWeights = {
  elasticityWeight: 0.35,
  statefulnessWeight: 0.30,
  loadCapacityWeight: 0.35,
};

export const PERF_SCALE_RUBRIC = { performancePts: 15, scalabilityPts: 20 } as const;

/**
 * Scalability dimension (20% of overall maturity) scoring engine.
 * Evaluates elasticity, statelessness/DB isolation, and peak load capacity using 0..1 penalty signals.
 */
export class ScalabilityEngineService {
  private readonly weights: ScalabilityWeights;
  private readonly gateThreshold: number;
  private readonly gateCap: number;

  constructor(
    weights: ScalabilityWeights = DEFAULT_SCALABILITY_WEIGHTS,
    gateThreshold = 0.8,
    gateCap = 50
  ) {
    this.weights = normalizeWeights(weights, 'scalability');
    this.gateThreshold = gateThreshold;
    this.gateCap = gateCap;
  }

  /**
   * Calculates the 0-100 S-Score using `SScore = 100 * (1 - TotalPenalty)` and applies
   * the gate rule when any single component penalty meets or exceeds `gateThreshold`.
   */
  public calculateSScore(signals: ScalabilitySignals): SEvaluationResult {
    const startTime = performance.now();

    const { score: sScore, gateApplied, penaltyPts } = evaluateGatedPenaltyScore(
      [signals.elasticityScore, signals.statefulnessScore, signals.loadCapacityScore],
      [this.weights.elasticityWeight, this.weights.statefulnessWeight, this.weights.loadCapacityWeight],
      this.gateThreshold,
      this.gateCap
    );

    return {
      serviceId: signals.serviceId,
      timestamp: Date.now(),
      sScore,
      maturityTier: MaturityTierMapper.mapScoreToTier(sScore),
      gateApplied,
      componentPenalties: {
        elasticityPenaltyPts: penaltyPts[0],
        statefulnessPenaltyPts: penaltyPts[1],
        loadCapacityPenaltyPts: penaltyPts[2],
      },
      evaluationLatencyMs: parseFloat((performance.now() - startTime).toFixed(2)),
    };
  }
}

/**
 * Combines 0-100 P-Score (15% weight) and S-Score (20% weight) into a 35-point dimension rollup.
 * Non-finite inputs default to 0 so missing data never inflates the rollup score.
 */
export function rollupPerfScale(serviceId: string, pScore: number, sScore: number): PerfScaleRollup {
  const p = Math.min(100, Math.max(0, Number.isFinite(pScore) ? pScore : 0));
  const s = Math.min(100, Math.max(0, Number.isFinite(sScore) ? sScore : 0));
  const maxDimensionPts = PERF_SCALE_RUBRIC.performancePts + PERF_SCALE_RUBRIC.scalabilityPts;

  const performancePts = parseFloat(((p / 100) * PERF_SCALE_RUBRIC.performancePts).toFixed(2));
  const scalabilityPts = parseFloat(((s / 100) * PERF_SCALE_RUBRIC.scalabilityPts).toFixed(2));
  const totalPts = parseFloat((performancePts + scalabilityPts).toFixed(2));

  return {
    serviceId,
    performancePts,
    scalabilityPts,
    totalPts,
    totalPercentOfDimension: parseFloat(((totalPts / maxDimensionPts) * 100).toFixed(1)),
  };
}
