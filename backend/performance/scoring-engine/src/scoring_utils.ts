// Shared validation, normalization, and gated penalty-scoring helpers for sibling scoring engines.

/**
 * Clamps a penalty-style signal to [0, 1].
 * Non-finite values (NaN, Infinity) map to 1.0 (worst case) so missing data never inflates a score.
 */
export function clamp01(value: number): number {
  return Number.isFinite(value) ? Math.min(1, Math.max(0, value)) : 1;
}

/**
 * Validates and normalizes a weight object without mutating the caller's input.
 * Throws if any weight is non-finite, negative, or if the sum is <= 0.
 */
export function normalizeWeights<T extends object>(weights: T, engineName: string): T {
  const copy = { ...weights };
  const entries = Object.entries(copy) as [keyof T, unknown][];
  const values = entries.map(([, val]) => Number(val));
  const total = values.reduce((sum, val) => sum + val, 0);

  if (!values.every(Number.isFinite) || values.some(val => val < 0) || total <= 0) {
    throw new Error(`Invalid ${engineName} weights`);
  }

  for (const [key] of entries) {
    (copy as Record<keyof T, number>)[key] = Number(copy[key]) / total;
  }

  return copy;
}

/**
 * Evaluates a weighted penalty score (0-100) with a critical-component gate rule
 * to prevent additive masking of severe single-dimension degradation.
 */
export function evaluateGatedPenaltyScore(
  rawSignals: readonly number[],
  normalizedWeights: readonly number[],
  gateThreshold: number,
  gateCap: number
): { score: number; gateApplied: boolean; penaltyPts: number[] } {
  const clamped = rawSignals.map(clamp01);
  const weighted = clamped.map((signal, idx) => signal * normalizedWeights[idx]);
  const totalPenalty = weighted.reduce((sum, val) => sum + val, 0);

  const rawScore = 100 * (1 - totalPenalty);
  const bounded = Math.min(100, Math.max(0, rawScore));
  const gateApplied = Math.max(...clamped) >= gateThreshold;
  const gatedScore = gateApplied ? Math.min(bounded, gateCap) : bounded;

  return {
    score: parseFloat(gatedScore.toFixed(1)),
    gateApplied,
    penaltyPts: weighted.map(val => parseFloat((val * 100).toFixed(1))),
  };
}
