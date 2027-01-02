import { MaturityTierMapper } from './maturity_mapper';
import { evaluateGatedPenaltyScore, normalizeWeights } from './scoring_utils';
import {
  PerfScaleRollup,
  ScalabilitySignals,
  ScalabilityWeights,
  SEvaluationResult,
} from './types';

// Canonical 20% Scalability Rubric (aligned 1:1 with pscore_engine.py):
// Scaling Responsiveness 7% (7/20 = 0.35), Resource Elasticity 6% (6/20 = 0.30), Scaling Stability 7% (7/20 = 0.35)
export const DEFAULT_SCALABILITY_WEIGHTS: ScalabilityWeights = {
  scalingResponsivenessWeight: 0.35,
  resourceElasticityWeight: 0.30,
  scalingStabilityWeight: 0.35,
};

export const PERF_SCALE_RUBRIC = { performancePts: 15, scalabilityPts: 20 } as const;

/**
 * Scalability dimension (20% of overall maturity) scoring engine.
 * Evaluates Scaling Responsiveness (35%), Resource Elasticity (30%), and Scaling Stability (35%)
 * using 0..1 penalty signals, with the critical-component gate rule (>= 0.80 -> cap 50).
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
      [
        signals.scalingResponsivenessScore,
        signals.resourceElasticityScore,
        signals.scalingStabilityScore,
      ],
      [
        this.weights.scalingResponsivenessWeight,
        this.weights.resourceElasticityWeight,
        this.weights.scalingStabilityWeight,
      ],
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
        scalingResponsivenessPenaltyPts: penaltyPts[0],
        resourceElasticityPenaltyPts: penaltyPts[1],
        scalingStabilityPenaltyPts: penaltyPts[2],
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
